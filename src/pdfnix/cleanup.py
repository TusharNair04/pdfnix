"""Copy and delete pages along with the document data that belongs to them.

A page stays in the file for as long as anything refers to it. Form fields, links,
named destinations and accessibility tags all do, so dropping it from the page list
isn't enough. Copied pages need the reverse: their own fields and link targets are
stored outside the page, and have to be copied without those of other pages.
"""

import re
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import pikepdf
from pikepdf import Array, Dictionary, Name

ObjectId = tuple[int, int]
_DIRECT = (0, 0)


def _id(value: Any) -> ObjectId:
    return getattr(value, "objgen", _DIRECT)


def _annotations(pages: Iterable[pikepdf.Object]) -> list[pikepdf.Object]:
    return [a for page in pages for a in page.get("/Annots", []) if isinstance(a, Dictionary)]


def _visible_annotations(doc: pikepdf.Pdf) -> set[ObjectId]:
    return {_id(item) for item in _annotations(page.obj for page in doc.pages)} - {_DIRECT}


def _erase(objects: Iterable[pikepdf.Object]) -> None:
    """Empty dictionaries, so that any reference left to them reveals nothing."""
    for obj in objects:
        for key in list(obj.keys()):
            del obj[key]


def isolate_pages(src: pikepdf.Pdf) -> None:
    """Prepare to copy pages without data from the pages that are left behind.

    Copying a field also copies its parent, and through that every field in the same
    group. Remove the links to them here. adopt_fields() restores those that are needed.
    """
    names = _named_destinations(src)
    seen: set[ObjectId] = set()
    pages = [page.obj for page in src.pages]
    annotations = _annotations(pages)
    for holder in [*pages, *annotations]:
        _link_directly(holder, names)
        # Field names need the parents, so settle them before the parents change.
        for action in _form_actions(holder):
            _update_fields(action, _field_name)
    for annotation in annotations:
        parent = annotation.get("/Parent")
        while isinstance(parent, Dictionary) and _id(parent) not in seen:
            seen.add(_id(parent))
            if "/Kids" in parent:
                del parent["/Kids"]
            parent = parent.get("/Parent")


def _actions(holder: pikepdf.Object) -> Iterator[pikepdf.Object]:
    seen: set[ObjectId] = set()
    pending = [holder.get("/A"), *(action for _, action in holder.get("/AA", Dictionary()).items())]
    while pending:
        action = pending.pop()
        if not isinstance(action, Dictionary) or _id(action) in seen:
            continue
        seen |= {_id(action)} - {_DIRECT}
        following = action.get("/Next")
        pending.extend(following if isinstance(following, Array) else [following])
        yield action


def _form_actions(holder: pikepdf.Object) -> Iterator[pikepdf.Object]:
    """Actions that refer to form fields, such as those of a reset button."""
    for action in _actions(holder):
        if action.get("/S") in (Name.ResetForm, Name.SubmitForm, Name.Hide):
            yield action


def _update_fields(action: pikepdf.Object, update: Callable[[Any], Any]) -> None:
    for key in ("/Fields", "/T"):
        value = action.get(key)
        if isinstance(value, Array):
            action[key] = Array([update(item) for item in value])
        elif value is not None:
            action[key] = update(value)


def _named_destinations(doc: pikepdf.Pdf) -> dict[bytes | str, Any]:
    names: dict[bytes | str, Any] = {}
    legacy = doc.Root.get("/Dests")
    if isinstance(legacy, Dictionary):
        names.update(legacy.items())
    for _, entries in _destination_leaves(doc):
        names.update((bytes(key), target) for key, target in entries)
    return names


def _destination_leaves(
    doc: pikepdf.Pdf,
) -> Iterator[tuple[pikepdf.Object, list[tuple[Any, Any]]]]:
    """Walk the name tree. pikepdf.NameTree cannot look up or delete UTF-16 names."""
    seen: set[ObjectId] = set()
    nodes = [doc.Root.get("/Names", Dictionary()).get("/Dests")]
    while nodes:
        node = nodes.pop()
        if not isinstance(node, Dictionary) or _id(node) in seen:
            continue
        seen |= {_id(node)} - {_DIRECT}
        nodes.extend(node.get("/Kids", []))
        entries = list(node.get("/Names", []))
        if entries:
            pairs = zip(entries[::2], entries[1::2], strict=False)
            yield node, [pair for pair in pairs if isinstance(pair[0], pikepdf.String)]


def _link_directly(holder: pikepdf.Object, names: dict[bytes | str, Any]) -> None:
    """Replace named destinations with the places they stand for.

    The names are stored outside the page and can mean something else in another document.
    """
    targets = [(holder, "/Dest")]
    for action in _actions(holder):
        if action.get("/S") == Name.GoTo:
            targets.append((action, "/D"))
            # An alternative target within the accessibility tags, which are not copied.
            if "/SD" in action:
                del action["/SD"]
    for owner, key in targets:
        target = owner.get(key)
        if isinstance(target, pikepdf.String):
            target = names.get(bytes(target))
        elif isinstance(target, Name):
            target = names.get(str(target))
        else:
            continue
        if isinstance(target, Dictionary):
            target = target.get("/D")
        if isinstance(target, Array):
            owner[key] = Array(list(target))


def _field_name(field: Any) -> Any:
    """Name a field in full, which works in place of a reference to it."""
    if not isinstance(field, Dictionary):
        return field
    parts: list[str] = []
    seen: set[ObjectId] = set()
    while isinstance(field, Dictionary) and _id(field) not in seen:
        seen.add(_id(field))
        if "/T" in field:
            parts.insert(0, str(field["/T"]))
        field = field.get("/Parent")
    return pikepdf.String(".".join(parts))


def _copy(out: pikepdf.Pdf, src: pikepdf.Pdf, value: Any) -> Any:
    if not isinstance(value, pikepdf.Object):
        return value
    return out.copy_foreign(value if value.is_indirect else src.make_indirect(value))


def adopt_fields(out: pikepdf.Pdf, src: pikepdf.Pdf, pages: Iterable[pikepdf.Page]) -> None:
    """Rebuild the form for pages copied from src, so that their fields stay fillable."""
    source = src.Root.get("/AcroForm")
    if not isinstance(source, Dictionary):
        return
    copied = [page.obj for page in pages]
    annotations = _annotations(copied)
    roots: list[pikepdf.Object] = []
    fields: dict[ObjectId, pikepdf.Object] = {}
    for field in annotations:
        if field.get("/Subtype") != Name.Widget or not field.is_indirect:
            continue
        while _id(field) not in fields:
            fields[_id(field)] = field
            parent = field.get("/Parent")
            if not isinstance(parent, Dictionary):
                roots.append(field)
                break
            if "/Kids" not in parent:
                parent.Kids = Array()
            parent.Kids.append(field)
            field = parent
    if not roots:
        return

    if "/AcroForm" not in out.Root:
        out.Root.AcroForm = out.make_indirect(Dictionary(Fields=Array()))
    form = out.Root.AcroForm
    # The two documents can have different defaults.
    for root in roots:
        for key in ("/DA", "/Q"):
            if key in source and key not in root:
                root[key] = _copy(out, src, source[key])
    renamed = _rename_fields(roots, {str(f.get("/T", "")) for f in form.get("/Fields", [])})
    if renamed:
        for holder in [*copied, *annotations]:
            for action in _form_actions(holder):
                _update_fields(action, lambda name: _renamed_field(name, renamed))
    form.Fields = Array([*form.get("/Fields", []), *roots])
    order = [_copy(out, src, f) for f in source.get("/CO", []) if isinstance(f, Dictionary)]
    order = [field for field in order if _id(field) in fields]
    if order:
        form.CO = Array([*form.get("/CO", []), *order])
    if source.get("/NeedAppearances"):
        form.NeedAppearances = True
    _adopt_fonts(out, src, form, source, fields.values())


def _rename_fields(roots: list[pikepdf.Object], taken: set[str]) -> dict[str, str]:
    """Fields with the same name share one value, so tell those of two documents apart."""
    renamed: dict[str, str] = {}
    names = {str(root.get("/T", "")) for root in roots}
    for root in roots:
        name = str(root.get("/T", ""))
        if name in taken:
            number = 1
            while f"{name}+{number}" in taken | names:
                number += 1
            renamed[name] = f"{name}+{number}"
            root.T = pikepdf.String(renamed[name])
    return renamed


def _renamed_field(name: Any, renamed: dict[str, str]) -> Any:
    if not isinstance(name, pikepdf.String):
        return name
    root, dot, rest = str(name).partition(".")
    return pikepdf.String(renamed.get(root, root) + dot + rest)


def _adopt_fonts(
    out: pikepdf.Pdf,
    src: pikepdf.Pdf,
    form: pikepdf.Object,
    source: pikepdf.Object,
    fields: Iterable[pikepdf.Object],
) -> None:
    """Copy the fonts used to fill in fields, renaming those that differ from existing ones."""
    renamed: dict[str, str] = {}
    resources = source.get("/DR", Dictionary())
    for kind in ("/Font", "/Encoding"):
        for name, value in resources.get(kind, Dictionary()).items():
            if "/DR" not in form:
                form.DR = Dictionary()
            if kind not in form.DR:
                form.DR[kind] = Dictionary()
            existing = form.DR[kind]
            title, number = name, 0
            while title in existing and existing[title] != value:
                number += 1
                title = f"{name}_{number}"
            if title not in existing:
                existing[title] = _copy(out, src, value)
            if kind == "/Font" and title != name:
                renamed[name] = title
    if not renamed:
        return
    for field in fields:
        if "/DA" in field:
            appearance = re.sub(
                r"/[^\s/\[\]()<>{}%]+",
                lambda match: renamed.get(match[0], match[0]),
                str(field["/DA"]),
            )
            field.DA = pikepdf.String(appearance)


def copy_bookmarks(out: pikepdf.Pdf, src: pikepdf.Pdf) -> list[pikepdf.OutlineItem]:
    """Recreate the bookmarks of a document after copying its pages."""
    try:
        items = src.open_outline(max_depth=256).root
    except (pikepdf.OutlineStructureError, ValueError):
        return []  # Damaged bookmarks shouldn't stop the pages from being copied.
    names = _named_destinations(src)

    def copy(item: pikepdf.OutlineItem) -> pikepdf.OutlineItem:
        target = Dictionary()
        if item.destination is not None:
            target.Dest = item.destination
        elif item.action is not None:
            target.A = item.action
        _link_directly(target, names)
        new = pikepdf.OutlineItem(
            item.title,
            destination=_copy(out, src, target.get("/Dest")),
            action=_copy(out, src, target.get("/A")),
            color=item.color,
            flags=item.flags,
        )
        new.is_closed = item.is_closed
        new.children = [copy(child) for child in item.children]
        return new

    return [copy(item) for item in items]


def delete_pages(doc: pikepdf.Pdf, indices: Iterable[int]) -> None:
    """Delete pages in place, along with the fields, bookmarks and tags that belong to them."""
    deleted = {index: doc.pages[index].obj for index in indices}
    pages = {_id(page) for page in deleted.values()}
    names = _prune_destinations(doc, pages)
    if "/Outlines" in doc.Root:
        with doc.open_outline(max_depth=256) as outline:
            _prune_bookmarks(outline.root, pages, names)
    if _is_deleted(doc.Root.get("/OpenAction"), pages, names):
        del doc.Root["/OpenAction"]
    for index in sorted(deleted, reverse=True):
        del doc.pages[index]

    visible = _visible_annotations(doc)
    annotations = [a for a in _annotations(deleted.values()) if _id(a) not in visible]
    _prune_fields(doc)
    _prune_tags(doc, [*deleted.values(), *annotations])
    _erase([*deleted.values(), *annotations])


def _is_deleted(target: Any, pages: set[ObjectId], names: set[bytes | str]) -> bool:
    """Check a destination or GoTo action, which can name its destination or spell it out."""
    if isinstance(target, Dictionary) and target.get("/S") == Name.GoTo:
        target = target.get("/D")
    if isinstance(target, pikepdf.String):
        return bytes(target) in names
    if isinstance(target, Name):
        return str(target) in names
    if isinstance(target, Dictionary):
        target = target.get("/D")
    return isinstance(target, Array) and len(target) > 0 and _id(target[0]) in pages


def _prune_destinations(doc: pikepdf.Pdf, pages: set[ObjectId]) -> set[bytes | str]:
    """Remove the named destinations on deleted pages and return their names."""
    names: set[bytes | str] = set()
    legacy = doc.Root.get("/Dests")
    if isinstance(legacy, Dictionary):
        for key in list(legacy.keys()):
            if _is_deleted(legacy[key], pages, set()):
                names.add(key)
                del legacy[key]

    for node, entries in _destination_leaves(doc):
        kept = []
        for key, target in entries:
            if _is_deleted(target, pages, set()):
                names.add(bytes(key))
            else:
                kept += [key, target]
        if len(kept) < 2 * len(entries):
            node.Names = Array(kept)
    return names


def _prune_bookmarks(
    items: list[pikepdf.OutlineItem], pages: set[ObjectId], names: set[bytes | str]
) -> None:
    """Drop bookmarks to deleted pages, promoting surviving children."""
    kept = []
    for item in items:
        _prune_bookmarks(item.children, pages, names)
        target = item.destination if item.action is None else item.action
        if _is_deleted(target, pages, names):
            kept.extend(item.children)
        else:
            kept.append(item)
    items[:] = kept


def _prune_fields(doc: pikepdf.Pdf) -> None:
    """Drop form fields that aren't shown on any page."""
    form = doc.Root.get("/AcroForm")
    if not isinstance(form, Dictionary):
        return
    visible = _visible_annotations(doc)
    seen: set[ObjectId] = set()
    dropped: list[pikepdf.Object] = []

    def prune(field: Any) -> bool:
        if not isinstance(field, Dictionary) or _id(field) in seen:
            return False
        seen.update({_id(field)} - {_DIRECT})
        kids = list(field.get("/Kids", []))
        kept = [kid for kid in kids if prune(kid)]
        if not kept and _id(field) not in visible:
            dropped.append(field)
            return False
        if len(kept) < len(kids):
            field.Kids = Array(kept)
        return True

    fields = [field for field in form.get("/Fields", []) if prune(field)]
    # XFA repeats the whole form, including the values on other pages.
    if "/XFA" in form:
        del form["/XFA"]
    if "/CO" in form:
        gone = {_id(field) for field in dropped}
        form.CO = Array([field for field in form.CO if _id(field) not in gone])
    if fields:
        form.Fields = Array(fields)
    else:
        del doc.Root["/AcroForm"]
    _erase(dropped)


def _prune_tags(doc: pikepdf.Pdf, deleted: list[pikepdf.Object]) -> None:
    """Drop accessibility tags for deleted pages and annotations.

    Tags can hold text of their own, such as image descriptions.
    """
    root = doc.Root.get("/StructTreeRoot")
    if not isinstance(root, Dictionary):
        return
    # Tags can be nested too deeply for recursion. List parents first, then work backwards.
    elements: list[tuple[pikepdf.Object, list[Any]]] = []
    seen: set[ObjectId] = set()
    pending: list[Any] = [root]
    while pending:
        element = pending.pop()
        if _id(element) in seen:
            continue
        seen.add(_id(element))
        content = element.get("/K")
        items = list(content) if isinstance(content, Array) else [content]
        for i, item in enumerate(items):
            if isinstance(item, Dictionary) and item.get("/Type") not in (Name.MCR, Name.OBJR):
                items[i] = item if item.is_indirect else doc.make_indirect(item)
                pending.append(items[i])
        elements.append((element, [item for item in items if item is not None]))

    gone = {_id(obj) for obj in deleted} - {_DIRECT}
    dropped: dict[ObjectId, pikepdf.Object] = {}
    for element, items in reversed(elements):
        on_deleted_page = _id(element.get("/Pg")) in gone
        kept = []
        for item in items:
            if not isinstance(item, Dictionary):
                keep = not on_deleted_page  # The number of some marked content on /Pg.
            elif item.get("/Type") in (Name.MCR, Name.OBJR):
                page = item.get("/Pg", element.get("/Pg"))
                keep = _id(page) not in gone and _id(item.get("/Obj")) not in gone
            else:
                keep = _id(item) not in dropped
            if keep:
                kept.append(item)
        if not kept and (items or on_deleted_page):
            dropped[_id(element)] = element
            continue
        if on_deleted_page:
            del element["/Pg"]
        if len(kept) < len(items):
            element.K = Array(kept)
            # Replacement text covers the whole element, including what was deleted.
            for key in ("/ActualText", "/Alt", "/E"):
                if key in element:
                    del element[key]

    if _id(root) in dropped:
        for key in ("/StructTreeRoot", "/MarkInfo"):
            if key in doc.Root:
                del doc.Root[key]
    elif "/ParentTree" in root:
        parents = pikepdf.NumberTree(root.ParentTree)
        for obj in deleted:
            key = obj.get("/StructParents", obj.get("/StructParent"))
            if key is not None and int(key) in parents:
                del parents[int(key)]
    _erase(dropped.values())
