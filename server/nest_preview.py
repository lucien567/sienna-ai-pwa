"""Protected, private-only NEST UI experiment composition.

NEST assets are NOT open-source. This module composes a private preview without
editing upstream originals. Never serve the vendor assets from public web/.
"""

from __future__ import annotations

BOOTSTRAP = '<script id="bookshelf-app">'
BRIDGE_SCRIPT = (
    '<script src="/relay/app/nest-experiment/bridge.js"></script>'
    '<script src="/relay/app/nest-experiment/live-chat.js"></script>'
)
MOUNT = (
    'ReactDOM.createRoot(document.getElementById("root"))'
    '.render(/* @__PURE__ */ React.createElement(ShelfRoot, null));'
)

# These substitutions deliberately fail closed if the pinned upstream HTML changes.
# All mutations are disabled in this first read-only experiment.
_GUARDS = (
    ("function persistShelf() {", "return window.NEST_PRIVATE_BRIDGE.persist();"),
    ("function addUserBook(book) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("导入");'),
    ("function removeBook(id) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("删除书籍");'),
    ("function renameBook(id, title) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("修改书名");'),
    ("function upsertUserAnnotation(id, ann) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("批注编辑");'),
    ("function removeUserAnnotation(id, aid) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("删除批注");'),
    ("function appendReply(aid, reply) {", 'return window.NEST_PRIVATE_BRIDGE.blocked("回复");'),
    ("const setBookStatus = (id, status) => {", 'return window.NEST_PRIVATE_BRIDGE.blocked("阅读状态");'),
    ("const saveAnnotation = ({ color, note }) => {", 'return window.NEST_PRIVATE_BRIDGE.blocked("批注编辑");'),
    ("const addComment = (text) => {", 'return window.NEST_PRIVATE_BRIDGE.blocked("回复");'),
    ("const updateColor = (color) => {", 'return window.NEST_PRIVATE_BRIDGE.blocked("批注颜色");'),
    ("const deleteAnnotation = () => {", 'return window.NEST_PRIVATE_BRIDGE.blocked("删除批注");'),
)


def _replace_once(html: str, old: str, new: str) -> str:
    if html.count(old) != 1:
        raise ValueError(f"NEST source marker changed: {old[:64]}")
    return html.replace(old, new, 1)


def build_private_nest_html(original: str) -> str:
    """Keep original rendering, replace demo persistence and hydrate from Home."""
    html = _replace_once(original, BOOTSTRAP, BRIDGE_SCRIPT + BOOTSTRAP)
    for start, statement in _GUARDS:
        html = _replace_once(html, start, start + "\n  " + statement)
    # The hooks are composed in memory; NEST's original HTML stays unmodified.
    html = _replace_once(
        html,
        "  const hostDark = useShelfDark();",
        "  const hostDark = useShelfDark();\n"
        "  React.useEffect(() => {\n"
        "    window.NEST_PRIVATE_CHAT?.enterReader(book);\n"
        "    return () => window.NEST_PRIVATE_CHAT?.exitReader(book.id);\n"
        "  }, [bookId]);",
    )
    html = _replace_once(
        html,
        "  const saveAnchor = (anchor) => {",
        "  const saveAnchor = (anchor) => {\n"
        "    window.NEST_PRIVATE_CHAT?.onAnchor(book, anchor);",
    )
    html = _replace_once(
        html,
        MOUNT,
        "window.NEST_PRIVATE_BRIDGE.start({ "
        "BOOKS, SHELF_AUTHORS, SHELF_PROFILES, ReactDOM, React, ShelfRoot });",
    )
    return html
