from docx import Document
from docx.oxml.ns import qn
from pathlib import Path
from lxml import etree

path = Path(r"c:\Apps\WireTechCRM\data\docs\MR-Form.docx")
doc = Document(str(path))
for i, sdt in enumerate(doc.element.body.iter(qn("w:sdt"))):
    print("SDT", i)
    pr = sdt.find(qn("w:sdtPr"))
    if pr is not None:
        print(etree.tostring(pr, encoding="unicode")[:1200])
    content = sdt.find(qn("w:sdtContent"))
    if content is not None:
        print("content:", etree.tostring(content, encoding="unicode")[:800])
    print("---")
