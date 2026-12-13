"""Загрузка файлов: извлечение текста, разбиение на фрагменты, запись в память."""
import os, re, shutil, hashlib
from html.parser import HTMLParser

TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".log", ".json", ".xml", ".yaml", ".yml", ".ini", ".cfg", ".toml",
            ".py", ".js", ".ts", ".java", ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".sql", ".bat", ".ps1", ".sh", ".css"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


class _Strip(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def read_text_file(path):
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def extract_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".html", ".htm"):
        p = _Strip()
        p.feed(read_text_file(path))
        return "".join(p.out)
    if ext == ".pdf":
        from pypdf import PdfReader
        r = PdfReader(path)
        return "\n\n".join((pg.extract_text() or "") for pg in r.pages)
    if ext == ".docx":
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n\n".join(x for x in parts if x.strip())
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"Лист: {ws.title}")
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(cells):
                    parts.append(" | ".join(cells))
        return "\n".join(parts)
    if ext in IMAGE_EXT:
        return ""
    if ext in TEXT_EXT or not ext:
        return read_text_file(path)
    raise ValueError(f"Формат {ext} не поддерживается")


def chunk_text(text, size=1000, overlap=150):
    text = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n").replace("\r", "\n"))
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:
            cut = p.rfind(" ", 0, size)
            if cut < size // 2:
                cut = size
            piece, p = p[:cut].strip(), p[cut:].strip()
            if cur:
                chunks.append(cur)
                cur = ""
            if piece:
                chunks.append(piece)
        if not p:
            continue
        if len(cur) + len(p) + 2 <= size:
            cur = cur + "\n\n" + p if cur else p
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    if overlap and len(chunks) > 1:
        out = [chunks[0]]
        for i in range(1, len(chunks)):
            tail = chunks[i - 1][-overlap:]
            if " " in tail:
                tail = tail.split(" ", 1)[1]
            out.append((tail + " " + chunks[i]).strip())
        chunks = out
    return chunks


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ingest_file(mem, path, files_dir, log=print):
    name = os.path.basename(path)
    sha = sha256_file(path)
    existing = mem.doc_by_sha(sha)
    if existing:
        return {"name": name, "chunks": existing["chunks"], "chars": 0, "text": "", "note": "уже был загружен раньше"}
    ext = os.path.splitext(name)[1].lower()
    os.makedirs(files_dir, exist_ok=True)
    stored = os.path.join(files_dir, sha[:16] + ext)
    if not os.path.exists(stored):
        shutil.copy2(path, stored)
    text = extract_text(path)
    doc_id = mem.add_doc(name, stored, sha, os.path.getsize(path))
    if not text.strip():
        note = "изображение сохранено (обрабатывается моделью Qwen VL)" if ext in IMAGE_EXT else "текста в файле не найдено"
        return {"name": name, "chunks": 0, "chars": 0, "text": "", "note": note}
    n = 0
    for c in chunk_text(text):
        _, new = mem.add_fact(f"[{name}] {c}", category="file", source=name, source_type="file",
                              status="verified", ttl_days=None, doc_id=doc_id)
        n += 1 if new else 0
    mem.set_doc_chunks(doc_id, n)
    log(f"файл {name}: {n} фрагментов")
    return {"name": name, "chunks": n, "chars": len(text), "text": text, "note": ""}
