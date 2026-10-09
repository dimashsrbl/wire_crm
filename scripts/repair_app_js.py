from pathlib import Path

p = Path(r"c:\Apps\WireTechCRM\frontend\static\app.js")
s = p.read_text(encoding="utf-8-sig")

ba = bytearray()
for ch in s:
    o = ord(ch)
    if o < 256:
        ba.append(o)
    else:
        try:
            ba.extend(ch.encode("cp1251"))
        except UnicodeEncodeError:
            # keep utf-8 for unexpected chars
            ba.extend(ch.encode("utf-8"))

fixed = ba.decode("utf-8", errors="replace")
print("Дашборд" in fixed, "Выгрузить" in fixed, "Согласовать" in fixed, "Черновик" in fixed)
print("sample STATUS", "Черновик" in fixed)
# show STATUS_LABELS snippet
i = fixed.find("STATUS_LABELS")
print(repr(fixed[i : i + 120]))
p.write_text(fixed, encoding="utf-8", newline="\n")
print("written", len(fixed))
