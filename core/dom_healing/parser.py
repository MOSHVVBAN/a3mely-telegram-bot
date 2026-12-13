from core.dom_healing.store import *  # noqa: F401,F403

# ---------------------------------------------------------------------------

class _DOMNode:
    __slots__ = ("tag", "attrs", "text_parts", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_DOMNode | None" = None):
        self.tag = tag.lower()
        self.attrs = attrs
        self.text_parts: list[str] = []
        self.children: list[_DOMNode] = []
        self.parent = parent

    def get(self, key: str, default: Any = None) -> Any:
        val = self.attrs.get(key)
        if key == "class":
            return val.split() if isinstance(val, str) else (default if default is not None else [])
        return val if val is not None else default

    def get_text(self, separator: str = " ", strip: bool = True) -> str:
        chunks: list[str] = list(self.text_parts)
        for ch in self.children:
            sub = ch.get_text(separator=separator, strip=strip)
            if sub:
                chunks.append(sub)
        joined = separator.join(chunks)
        return re.sub(r"\s+", " ", joined).strip() if strip else joined

    def select(self, selector: str) -> list["_DOMNode"]:
        return _mini_css_select(self, selector)

    def select_one(self, selector: str) -> "_DOMNode | None":
        res = _mini_css_select(self, selector)
        return res[0] if res else None


class _MiniTreeBuilder(HTMLParser):
    _VOID = {"br", "hr", "img", "input", "meta", "link", "source", "area", "base", "col", "embed", "param", "track", "wbr"}
    _SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DOMNode("document", {})
        self.stack: list[_DOMNode] = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        attrs = {str(k).lower(): str(v or "") for k, v in attrs_list}
        node = _DOMNode(t, attrs, parent=self.stack[-1])
        self.stack[-1].children.append(node)
        if t not in self._VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == t:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        txt = re.sub(r"\s+", " ", data).strip()
        if txt:
            self.stack[-1].text_parts.append(txt)


def _parse_dom(html_or_soup: Any) -> Any:
    if hasattr(html_or_soup, "select"):
        return html_or_soup
    html_str = str(html_or_soup or "")[:300_000]
    try:
        soup = BeautifulSoup(html_str, "html.parser")
        if hasattr(soup, "select"):
            return soup
    except Exception:
        pass
    builder = _MiniTreeBuilder()
    try:
        builder.feed(html_str)
    except Exception:
        pass
    return builder.root


def _xpath_to_css(xpath: str) -> str:
    """Translate common XPath queries (`//div[@class='job-card']//a`) cleanly into CSS selectors."""
    xp = (xpath or "").strip()
    if not xp or not xp.startswith("/"):
        return xp
    xp = re.sub(r"^/+", "", xp)
    parts = [p for p in re.split(r"/{1,2}", xp) if p]
    css_parts: list[str] = []
    for part in parts:
        # Match tag[predicates]
        m = re.match(r"^([a-zA-Z0-9_*]+)(.*)$", part)
        if not m:
            continue
        tag = "" if m.group(1) == "*" else m.group(1).lower()
        preds = m.group(2)
        suff = ""
        for pm in re.finditer(r"\[([^\]]+)\]", preds):
            expr = pm.group(1).strip()
            mc = re.match(r"contains\(@class,\s*['\"]([^'\"]+)['\"]\)", expr)
            if mc:
                suff += f".{mc.group(1).strip().replace(' ', '.')}"
                continue
            me = re.match(r"@class\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if me:
                suff += "".join(f".{c}" for c in me.group(1).split() if c)
                continue
            mi = re.match(r"@id\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if mi:
                suff += f"#{mi.group(1).strip()}"
                continue
            ma = re.match(r"@([a-zA-Z0-9_-]+)\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if ma:
                suff += f"[{ma.group(1)}='{ma.group(2)}']"
                continue
            mhas = re.match(r"contains\(@([a-zA-Z0-9_-]+),\s*['\"]([^'\"]+)['\"]\)", expr)
            if mhas:
                suff += f"[{mhas.group(1)}*='{mhas.group(2)}']"
        css_parts.append((tag or "*") + suff)
    return " ".join(css_parts)


def _match_simple_selector(node: _DOMNode, token: str) -> bool:
    if not token or node.tag == "document":
        return False
    # Split optional [attr...] predicates first
    attrs_cond: list[tuple[str, str, str]] = []
    base = token
    for am in re.finditer(r"\[([a-zA-Z0-9_-]+)(\*=|\^=|\$=|=)?['\"]?([^'\"\]]*)['\"]?\]", token):
        attrs_cond.append((am.group(1).lower(), am.group(2) or "", am.group(3)))
    base = re.sub(r"\[[^\]]+\]", "", base)

    tag_req = ""
    id_req = ""
    cls_reqs: list[str] = []
    if base and base != "*":
        parts = re.split(r"([#.])", base)
        idx = 0
        if parts[0] and parts[0] not in ("#", "."):
            tag_req = parts[0].lower()
            idx = 1
        elif len(parts) > 0 and not parts[0]:
            idx = 1
        while idx + 1 < len(parts):
            sym, val = parts[idx], parts[idx + 1]
            if sym == "#":
                id_req = val
            elif sym == "." and val:
                cls_reqs.append(val.lower())
            idx += 2

    if tag_req and node.tag != tag_req:
        return False
    if id_req and node.attrs.get("id", "") != id_req:
        return False
    node_classes = {c.lower() for c in (node.attrs.get("class") or "").split()}
    for c in cls_reqs:
        if c not in node_classes:
            return False
    for a_name, op, a_val in attrs_cond:
        if a_name not in node.attrs:
            return False
        actual = str(node.attrs.get(a_name) or "")
        if op == "=" and actual != a_val:
            return False
        if op == "*=" and a_val not in actual:
            return False
        if op == "^=" and not actual.startswith(a_val):
            return False
        if op == "$=" and not actual.endswith(a_val):
            return False
    return True


def _walk_descendants(root: _DOMNode) -> list[_DOMNode]:
    out: list[_DOMNode] = []
    stack = list(reversed(root.children))
    while stack:
        cur = stack.pop()
        out.append(cur)
        if cur.children:
            stack.extend(reversed(cur.children))
    return out


def _mini_css_select(root: _DOMNode, selector: str) -> list[_DOMNode]:
    sel = (selector or "").strip()
    if not sel:
        return []
    if sel.startswith("/"):
        sel = _xpath_to_css(sel)
    results: list[_DOMNode] = []
    seen_ids: set[int] = set()
    for branch in [b.strip() for b in sel.split(",") if b.strip()]:
        tokens = [t.strip() for t in re.split(r"\s*>\s*|\s+", branch) if t.strip()]
        # Preserve direct child combinators by splitting carefully
        raw_parts = re.findall(r">|[^\s>]+", branch)
        if not raw_parts:
            continue
        current_nodes: list[_DOMNode] = [root]
        direct_child = False
        for part in raw_parts:
            if part == ">":
                direct_child = True
                continue
            next_nodes: list[_DOMNode] = []
            local_seen: set[int] = set()
            for cur in current_nodes:
                pool = cur.children if direct_child else _walk_descendants(cur)
                for cand in pool:
                    if id(cand) not in local_seen and _match_simple_selector(cand, part):
                        local_seen.add(id(cand))
                        next_nodes.append(cand)
            direct_child = False
            current_nodes = next_nodes
        for n in current_nodes:
            if id(n) not in seen_ids:
                seen_ids.add(id(n))
                results.append(n)
    return results


def _safe_select(node: Any, selector: str) -> list[Any]:
    sel = (selector or "").strip()
    if not sel or node is None:
        return []
    if sel.startswith("/"):
        sel = _xpath_to_css(sel)
    try:
        return list(node.select(sel))
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Compact Token-Lean DOM Skeleton for 1-Shot LLM Selector Discovery
# ---------------------------------------------------------------------------

def compact_html_skeleton(html_text: str, max_chars: int = 5500) -> str:
    """Compress raw HTML into a tiny structural skeleton preserving tags, classes, ids, hrefs, and short text."""
    raw = re.sub(r"<!--[\s\S]*?-->", "", str(html_text or "")[:250_000])
    raw = re.sub(r"<(script|style|noscript|svg|template)\b[^>]*>[\s\S]*?</\1>", "", raw, flags=re.IGNORECASE)
    dom = _parse_dom(raw)

    lines: list[str] = []

    def _visit(node: Any, depth: int = 0) -> None:
        if sum(len(ln) + 1 for ln in lines) >= max_chars or depth > 11:
            return
        tag = getattr(node, "name", None) or getattr(node, "tag", "")
        if not tag or tag in ("[document]", "document", "html", "head"):
            for ch in getattr(node, "children", []):
                if getattr(ch, "name", None) or getattr(ch, "tag", None):
                    _visit(ch, depth)
            return

        if tag in ("script", "style", "noscript", "svg", "path", "meta", "link"):
            return

        attrs = getattr(node, "attrs", {}) or {}
        attr_bits: list[str] = []
        if attrs.get("id"):
            attr_bits.append(f'id="{str(attrs["id"])[:40]}"')
        cls_val = attrs.get("class")
        if cls_val:
            cls_str = " ".join(cls_val) if isinstance(cls_val, list) else str(cls_val)
            if cls_str.strip():
                attr_bits.append(f'class="{cls_str.strip()[:70]}"')
        if tag == "a" and attrs.get("href"):
            href_val = str(attrs["href"]).strip()
            if not href_val.startswith(("data:", "javascript:")):
                attr_bits.append(f'href="{href_val[:90]}"')
        for extra_k in ("role", "data-testid", "itemprop", "aria-label"):
            if attrs.get(extra_k):
                attr_bits.append(f'{extra_k}="{str(attrs[extra_k])[:45]}"')

        # Direct own text (without children spam)
        own_text = ""
        if hasattr(node, "text_parts"):
            own_text = " ".join(node.text_parts)[:60]
        elif hasattr(node, "find_all"):
            own_text = " ".join(str(t).strip() for t in node.find_all(string=True, recursive=False) if str(t).strip())[:60]

        children_tags = [
            ch for ch in getattr(node, "children", [])
            if getattr(ch, "name", None) or getattr(ch, "tag", None)
        ]

        # Skip pure empty structural wrappers that have neither attributes nor own text nor leaf importance
        attr_s = (" " + " ".join(attr_bits)) if attr_bits else ""
        if attr_bits or own_text or tag in ("a", "h1", "h2", "h3", "article", "li", "tr", "main", "section"):
            indent = "  " * min(depth, 6)
            txt_part = f": {own_text}" if own_text else ""
            lines.append(f"{indent}<{tag}{attr_s}>{txt_part}")

        for ch in children_tags[:45]:
            _visit(ch, depth + 1)

    _visit(dom, 0)
    out = "\n".join(lines)
    return out[:max_chars]


# ---------------------------------------------------------------------------
# 1-Shot LLM Selector Discovery & Self-Validation

__all__ = ['_DOMNode', '_MiniTreeBuilder', '_parse_dom', '_xpath_to_css', '_match_simple_selector', '_walk_descendants', '_mini_css_select', '_safe_select', 'compact_html_skeleton']
