"""A small, strict XML reader for IPC-2581 files.

A board file can come from anyone, so the reader is built on the standard
library's expat parser with these rules:

* a document type declaration is refused. Without one a file cannot declare
  an entity, so there is nothing to expand (the "billion laughs" attack) and
  no external entity or DTD to fetch;
* the file size, the nesting depth and the number of elements are limited;
* nothing the file names (a schema location, a path) is opened.

It keeps only what the importer uses: element names without their namespace
prefix, attributes and children. Text between elements is dropped (IPC-2581
keeps its data in attributes). Subtrees the importer never reads (drawing
layers, package drawings, net test points) are skipped while parsing, which
is most of a real file.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from xml.parsers import expat

from fysa.limits import MB, check_size

#: The largest file read. The public Allegro test board is 3 MB.
MAX_FILE_BYTES = 1024 * MB
#: IPC-2581 nests about 12 deep; a file far past that is not one.
MAX_DEPTH = 64
#: Elements kept in memory (after skipping), about 1 GB of them.
MAX_ELEMENTS = 20_000_000


class XmlRefused(ValueError):
    """The file is not well-formed XML, or breaks one of the reader's rules."""


class Node:
    """One element: ``tag`` without a namespace prefix, its attributes ``a``
    and its child elements ``kids``."""
    __slots__ = ("tag", "a", "kids")

    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.a = attrs
        self.kids: list[Node] = []

    def get(self, name: str, default: str = "") -> str:
        return self.a.get(name, default)

    def child(self, tag: str) -> Node | None:
        for k in self.kids:
            if k.tag == tag:
                return k
        return None

    def children(self, tag: str) -> Iterator[Node]:
        return (k for k in self.kids if k.tag == tag)

    def walk(self, tag: str) -> Iterator[Node]:
        """Every descendant called *tag*, in document order."""
        stack = list(reversed(self.kids))
        while stack:
            n = stack.pop()
            if n.tag == tag:
                yield n
            stack.extend(reversed(n.kids))


def _local(name: str) -> str:
    return name.rsplit(":", 1)[-1]


def read_xml(path: str | Path,
             skip: Callable[[list[Node], str, dict[str, str]], bool] | None = None) -> Node:
    """Parse *path* and return its root element.

    ``skip(open elements, tag, attributes)`` is asked at each start tag; when
    it returns True the element is kept without its children."""
    path = Path(path)
    check_size(path, MAX_FILE_BYTES)
    parser = expat.ParserCreate()
    parser.buffer_text = True
    stack: list[Node] = []
    roots: list[Node] = []
    skipping = 0
    count = 0

    def refuse_doctype(*_args) -> None:
        raise XmlRefused(f"{path.name} has a document type declaration (DOCTYPE); FYSA "
                         "does not read XML files that declare entities")

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal skipping, count
        if skipping:
            skipping += 1
            return
        if len(stack) >= MAX_DEPTH:
            raise XmlRefused(f"{path.name} nests its elements more than {MAX_DEPTH} deep")
        count += 1
        if count > MAX_ELEMENTS:
            raise XmlRefused(f"{path.name} has more than {MAX_ELEMENTS:,} elements")
        tag = _local(name)
        node = Node(tag, attrs)
        if stack:
            stack[-1].kids.append(node)
        else:
            roots.append(node)
        if skip is not None and skip(stack, tag, attrs):
            skipping = 1
        else:
            stack.append(node)

    def end(_name: str) -> None:
        nonlocal skipping
        if skipping:
            skipping -= 1
            return
        stack.pop()

    parser.StartDoctypeDeclHandler = refuse_doctype
    parser.EntityDeclHandler = refuse_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        with open(path, "rb") as fh:
            parser.ParseFile(fh)
    except expat.ExpatError as e:
        raise XmlRefused(f"{path.name} is not well-formed XML: {e}") from e
    if not roots:
        raise XmlRefused(f"{path.name} holds no XML element")
    return roots[0]
