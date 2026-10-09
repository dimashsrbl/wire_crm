from docx import Document
from docx.oxml.ns import qn
from pathlib import Path
from lxml import etree

path = Path(r"c:\Apps\WireTechCRM\data\docs\MR-Form.docx")
doc = Document(str(path))
body = doc.element.body

def xpath_str(el):
    parts = []
    cur = el
    while cur is not None:
        tag = cur.tag.split("}")[-1] if isinstance(cur.tag, str) else str(cur.tag)
        parent = cur.getparent()
        if parent is not None:
            same = [c for c in parent if c.tag == cur.tag]
            idx = same.index(cur) if cur in same else 0
            parts.append(f"{tag}[{idx}]")
        else:
            parts.append(tag)
        cur = parent
    return "/".join(reversed(parts))

for i, sdt in enumerate(body.iter(qn("w:sdt"))):
    items = [li.get(qn("w:value")) for li in sdt.iter(qn("w:listItem"))]
    texts = [t.text for t in sdt.iter(qn("w:t"))]
    parent = sdt.getparent()
    print("SDT", i, "items=", items)
    print("  texts=", texts)
    print("  path=", xpath_str(sdt))
    print("  parent tag=", parent.tag if parent is not None else None)
    # find enclosing tc
    tc = sdt
    while tc is not None and (not isinstance(tc.tag, str) or not tc.tag.endswith("}tc")):
        tc = tc.getparent()
    if tc is not None:
        # which row/cell in table0
        table = doc.tables[0]
        for ri, row in enumerate(table.rows):
            for ci, cell in enumerate(row.cells):
                if cell._tc is tc:
                    print(f"  -> table cell r{ri} c{ci} celltext={repr(cell.text[:60])}")
                    break
    print("  xml=", etree.tostring(sdt, encoding="unicode")[:800])
    print()

# Also dump raw row2/row4 tc xml lengths and children tags
table = doc.tables[0]
for ri in (2, 4):
    seen=set()
    for ci, c in enumerate(table.rows[ri].cells):
        if id(c._tc) in seen: continue
        seen.add(id(c._tc))
        kids = [k.tag.split('}')[-1] for k in c._tc]
        print(f"r{ri} unique cell kids={kids}")
        print(c._tc.xml[:1000])
        print("---")
