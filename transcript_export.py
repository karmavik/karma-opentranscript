"""Transcription export utilities. No text rewriting."""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED
import math

def timestamp(seconds):
    n=max(0,int(seconds))
    return f"{n//3600:02}:{n//60%60:02}:{n%60:02}"

def paragraphs(segments):
    result=[]
    for s in segments:
        text=s["text"].strip()
        if not text:
            continue
        start=float(s["start"]); end=float(s["end"])
        if not (math.isfinite(start) and math.isfinite(end) and 0<=start<=end):
            raise ValueError("Invalid times")
        speaker=s.get("speaker","Unassigned").strip() or "Unassigned"
        prev=result[-1] if result else None
        # Combine adjacent recognized sentences without modifying any words.
        if prev and speaker==prev["speaker"] and start-prev["end"]<=2 and end-prev["start"]<=35:
            prev["text"]+=" "+text
            prev["end"]=end
        else:
            result.append(dict(start=start,end=end,text=text,speaker=speaker))
    return result

def docx_bytes(title, blocks):
    def p(value,bold=False,size=24):
        value=escape("".join(ch for ch in value if ch in "\t\n\r" or 32<=ord(ch)<=0xD7FF or 0xE000<=ord(ch)<=0xFFFD or 0x10000<=ord(ch)<=0x10FFFF))
        b="<w:b/>" if bold else ""
        return f'<w:p><w:pPr><w:spacing w:after="140" w:line="300" w:lineRule="auto"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{b}<w:sz w:val="{size}"/></w:rPr><w:t xml:space="preserve">{value}</w:t></w:r></w:p>'
    body=p(title,True,28)
    previous=None
    for block in blocks:
        if block["speaker"]!=previous:
            body+=p(block["speaker"],True)
            previous=block["speaker"]
        body+=p(timestamp(block["start"])+" - "+block["text"])
    document='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+body+'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr></w:body></w:document>'
    content_types='<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    rels='<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    out=BytesIO()
    with ZipFile(out,"w",compression=ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",content_types)
        z.writestr("_rels/.rels",rels)
        z.writestr("word/document.xml",document)
    return out.getvalue()
