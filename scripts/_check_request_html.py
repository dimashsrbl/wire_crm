import re
from pathlib import Path

js = Path("frontend/static/app.js").read_text(encoding="utf-8")
start = js.find("pr-with-chat request-with-chat")
start = js.rfind("<div", 0, start)
end = js.find("if (selectedStage)", start)
chunk = js[start:end]
chunk = chunk[: chunk.rfind("`")]
# Replace side chat call with aside stub; strip simple ${} without backticks
s = re.sub(r"\$\{entitySideChatHtml\([^)]*\)\}", "<aside class='side'></aside>", chunk)
# Remove template expressions that are only simple (no nested template literals)
# Keep both branches of stage ternaries by preferring longer content via crude replace

def take_backtick_blocks(text):
    """Replace ${...} containing backticks with concatenation of all backtick contents."""
    out = []
    i = 0
    while i < len(text):
        if text.startswith("${", i):
            # find matching } with nest, tracking backticks
            j = i + 2
            depth = 1
            parts = []
            while j < len(text) and depth:
                if text[j] == "`":
                    j += 1
                    buf = []
                    while j < len(text) and text[j] != "`":
                        buf.append(text[j])
                        j += 1
                    parts.append("".join(buf))
                    if j < len(text) and text[j] == "`":
                        j += 1
                    continue
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            out.append("".join(parts) if parts else "Y")
            i = j
        else:
            out.append(text[i])
            i += 1
    return "".join(out)

s2 = take_backtick_blocks(s)
s2 = re.sub(r"\$\{[^}]+\}", "Y", s2)
Path("scripts/_request_expanded.html").write_text(s2, encoding="utf-8")

stack = []
aside_stack = None
for t in re.findall(r"</?(?:div|aside|form)\b[^>]*>", s2, re.I):
    closing = t.startswith("</")
    name = re.match(r"</?(div|aside|form)", t, re.I).group(1).lower()
    if closing:
        if stack and stack[-1] == name:
            stack.pop()
        elif stack:
            print("MISMATCH close", name, "top", stack[-1])
            stack.pop()
        else:
            print("EXTRA close", name)
    else:
        stack.append(name)
        if name == "aside":
            aside_stack = list(stack)

print("aside parents:", aside_stack)
print("final stack:", stack)
print("div", s2.count("<div"), "/", s2.count("</div>"))
ok = aside_stack == ["div", "aside"] or (
    aside_stack and aside_stack[0] == "div" and aside_stack[-1] == "aside" and len(aside_stack) == 2
)
print("SIDE_CHAT_OK" if ok else "SIDE_CHAT_NESTED_WRONG")
