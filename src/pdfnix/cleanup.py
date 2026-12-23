"""Keep the contents of deleted and unselected pages out of saved documents.

A page stays in the file for as long as anything refers to it. Form fields, links,
named destinations and accessibility tags all do, so dropping it from the page list
isn't enough.
"""

from collections.abc import Iterable, Iterator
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


def isolate_fields(src: pikepdf.Pdf) -> None:
    """Prepare to copy pages without the form fields shown on other pages.

    Copying a field also copies its parent, and through that every field in the same
    group. Remove the links to them here. adopt_fields() restores those that are needed.
    """
    seen: set[ObjectId] = set()
    pages = [page.obj for page in src.pages]
    annotations = _annotations(pages)
    # Names need the parents, so settle them before the parents change.
    for holder in [*pages, *annotations]:
        for action in _form_actions(holder):
            for key in ("/Fields", "/T"):
                value = action.get(key)
                if isinstance(value, Array):
                    action[key] = Array([_field_name(item) for item in value])
                elif value is not None:
                    action[key] = _field_name(value)
    for annotation in annotations:
        parent = annotation.get("/Parent")
        while isinstance(parent, Dictionary) and _id(parent) not in seen:
            seen.add(_id(parent))
            if "/Kids" in parent:
                del parent["/Kids"]
            parent = parent.get("/Parent")


def _form_actions(holder: pikepdf.Object) -> Iterator[pikepdf.Object]:
    """Actions that refer to form fields, such as those of a reset button."""
    seen: set[ObjectId] = set()
    pending = [holder.get("/A"), *(action for _, action in holder.get("/AA", Dictionary()).items())]
    while pending:
        action = pending.pop()
        if not isinstance(action, Dictionary) or _id(action) in seen:
            continue
        seen |= {_id(action)} - {_DIRECT}
        following = action.get("/Next")
        pending.extend(following if isinstance(following, Array) else [following])
        if action.get("/S") in (Name.ResetForm, Name.SubmitForm, Name.Hide):
            yield action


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


def adopt_fields(out: pikepdf.Pdf, src: pikepdf.Pdf, pages: Iterable[pikepdf.Page]) -> None:
    """Rebuild the form for pages copied from src, so that their fields stay fillable."""
    source = src.Root.get("/AcroForm")
    if not isinstance(source, Dictionary):
        return
    roots: list[pikepdf.Object] = []
    linked: set[ObjectId] = {_DIRECT}
    for field in _annotations(page.obj for page in pages):
        if field.get("/Subtype") != Name.Widget:
            continue
        while _id(field) not in linked:
            linked.add(_id(field))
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

    def copy(value: Any) -> Any:
        if not isinstance(value, pikepdf.Object):
            return value
        return out.copy_foreign(value if value.is_indirect else src.make_indirect(value))

    if "/AcroForm" not in out.Root:
        out.Root.AcroForm = out.make_indirect(Dictionary(Fields=Array()))
    form = out.Root.AcroForm
    taken = {str(field.get("/T", "")) for field in form.get("/Fields", [])}
    for root in roots:
        name = title = str(root.get("/T", ""))
        number = 1
        while title in taken:
            title = f"{name}+{number}"
            number += 1
        if title != name:
            root.T = pikepdf.String(title)
        # The two documents can have different defaults.
        for key in ("/DA", "/Q"):
            if key in source and key not in root:
                root[key] = copy(source[key])
    form.Fields = Array([*form.get("/Fields", []), *roots])
    order = [copy(field) for field in source.get("/CO", []) if isinstance(field, Dictionary)]
    order = [field for field in order if _id(field) in linked]
    if order:
        form.CO = Array([*form.get("/CO", []), *order])
    if source.get("/NeedAppearances"):
        form.NeedAppearances = True
    resources = source.get("/DR", Dictionary())
    for kind in ("/Font", "/Encoding"):
        for name, value in resources.get(kind, Dictionary()).items():
            if "/DR" not in form:
                form.DR = Dictionary()
            if kind not in form.DR:
                form.DR[kind] = Dictionary()
            if name not in form.DR[kind]:
                form.DR[kind][name] = copy(value)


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

    # pikepdf.NameTree cannot delete UTF-16 keys, so filter the leaves directly.
    seen: set[ObjectId] = set()
    nodes = [doc.Root.get("/Names", Dictionary()).get("/Dests")]
    while nodes:
        node = nodes.pop()
        if not isinstance(node, Dictionary) or _id(node) in seen:
            continue
        seen |= {_id(node)} - {_DIRECT}
        nodes.extend(node.get("/Kids", []))
        entries = list(node.get("/Names", []))
        kept = []
        for key, target in zip(entries[::2], entries[1::2], strict=False):
            if _is_deleted(target, pages, set()):
                names.add(bytes(key))
            else:
                kept += [key, target]
        if len(kept) < len(entries):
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
