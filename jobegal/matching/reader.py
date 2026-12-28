"""Isolated parser worker. Only document bytes arrive over stdin."""

import sys
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def extract(data, kind):
    stream = BytesIO(data)
    if kind == "pdf":
        from pypdf import PdfReader

        if not data.startswith(b"%PDF-"):
            raise ValueError
        pdf = PdfReader(stream, strict=True)
        if pdf.is_encrypted or len(pdf.pages) > 40:
            raise ValueError
        return "\n".join(p.extract_text() for p in pdf.pages)
    with ZipFile(stream) as z:
        entries = z.infolist()
        if (
            len(entries) > 300
            or sum(x.file_size for x in entries) > 12000000
            or len(set(z.namelist())) != len(entries)
        ):
            raise ValueError
        for f in entries:
            if (
                f.flag_bits & 1
                or ".." in f.filename
                or f.filename.startswith(("/", "\\"))
                or f.filename.lower().endswith((".bin", ".exe"))
            ):
                raise ValueError
        if b"macroenabled" in z.read("[Content_Types].xml").lower():
            raise ValueError
        xml = z.read("word/document.xml").decode("utf-8")
        if "<!" in xml:
            raise ValueError
        root = ET.fromstring(xml)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        if root.tag != ns + "document":
            raise ValueError
        return "\n".join(
            "".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p")
        )


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    result = extract(sys.stdin.buffer.read(), sys.argv[1])
    if len(result) > 150000:
        sys.exit(1)
    sys.stdout.buffer.write(result.encode())
