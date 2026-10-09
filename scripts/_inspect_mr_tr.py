from docx import Document
from docx.oxml.ns import qn
from pathlib import Path
from lxml import etree

path = Path(r"c:\Apps\WireTechCRM\data\docs\MR-Form.docx")
doc = Document(str(path))
table = doc.tables[0]
for ri in (2, 4):
    tr = table.rows[ri]._tr
    print(f"\n======== ROW {ri} ========")
    for child in tr:
        tag = child.tag.split("}")[-1]
        if tag == "tc":
            texts = [t.text or "" for t in child.iter(qn("w:t"))]
            print(f"  tc texts={texts!r} gridSpan={[x.get(qn('w:val')) for x in child.iter(qn('w:gridSpan'))]}")
        elif tag == "sdt":
            items = [li.get(qn("w:value")) for li in child.iter(qn("w:listItem"))]
            texts = [t.text or "" for t in child.iter(qn("w:t"))]
            # sdt may wrap tc
            inner_tcs = list(child.iter(qn("w:tc")))
            print(f"  sdt items={items}")
            print(f"  sdt content texts={texts!r}")
            print(f"  sdt inner tc count={len(inner_tcs)}")
            for tc in inner_tcs[:2]:
                print("   tc xml head:", etree.tostring(tc, encoding="unicode")[:400])
        else:
            print(f"  {tag}")
