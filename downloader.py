"""Загрузка GGUF-моделей и mmproj; движок поставляется только внутри EXE."""
import os, re, json, time, ssl, socket, shutil, urllib.request, urllib.error, urllib.parse

UA = {"User-Agent": "LocalAgent"}
THREE_DAYS_SEC = 3 * 86400


def format_eta(seconds):
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "расчёт…"
    sec = int(seconds)
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}ч {m:02d}м"
    if m:
        return f"{m}м {s:02d}с"
    return f"{s}с"


def make_progress_tracker(on_update, clock=time.monotonic):
    """Progress in bytes; speed counts newly received bytes, not resumed bytes."""
    state = {"last_t": None, "last_d": None, "speed": 0.0, "last_sample": None}

    def cb(done, total):
        now = clock()
        if state["last_t"] is None or done < state["last_sample"]:
            state.update(last_t=now, last_d=done, speed=0.0)
        else:
            dt = now - state["last_t"]
            if dt >= 0.25:
                inst = max(0.0, (done - state["last_d"]) / dt)
                state["speed"] = inst if state["speed"] == 0 else (0.7 * state["speed"] + 0.3 * inst)
                state.update(last_t=now, last_d=done)
        state["last_sample"] = done
        pct = min(100.0, max(0.0, 100.0 * done / total)) if total else None
        rem = (0 if total and done >= total else
               (total - done) / state["speed"] if total and state["speed"] > 0 else None)
        on_update(done, total, pct, format_eta(rem), state["speed"] / 1e6)

    return cb


def combined_progress(items, progress, initial=None):
    """Convert each file's byte counts into totals for a multi-file component.
    Count existing complete and partial files before the first network sample.
    Unknown lengths keep the aggregate percentage indeterminate until known.
    """
    if not progress:
        return None
    sizes = {name: max(0, int(size or 0)) for name, size in items}
    received = {name: max(0, int((initial or {}).get(name, 0))) for name in sizes}
    for name in sizes:
        if sizes[name]:
            received[name] = min(received[name], sizes[name])

    def report(name, done, total):
        if total:
            sizes[name] = int(total)
        received[name] = max(0, min(int(done), sizes[name])) if sizes[name] else max(0, int(done))
        total_bytes = sum(sizes.values()) if all(sizes.values()) else 0
        progress(name, sum(received.values()), total_bytes)

    if sizes:
        name = next(iter(sizes))
        report(name, received[name], sizes[name])
    return report


def partial_size(path, expected=None):
    try:
        size = os.path.getsize(path + ".part")
        return min(size, expected) if expected else size
    except OSError:
        return 0


def _ssl_contexts():
    ctxs = []
    try:
        import truststore
        ctxs.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    try:
        import certifi
        ctxs.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    ctxs.append(ssl.create_default_context())
    return ctxs


def _is_cert_error(e):
    r = getattr(e, "reason", e)
    return isinstance(r, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)


def urlopen(req, timeout=60):
    last = None
    for ctx in _ssl_contexts():
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except (urllib.error.URLError, ssl.SSLError) as e:
            if isinstance(e, urllib.error.HTTPError) or not _is_cert_error(e):
                raise
            last = e
    raise RuntimeError("Не удалось проверить сертификат сайта (SSL). Проверьте дату/время Windows или настройки HTTPS "
                       f"в антивирусе. Подробности: {last}")


def http_json(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf8"))


def http_json_all(url, timeout=30, max_pages=50):
    out = []
    for _ in range(max_pages):
        with urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            data = json.loads(r.read().decode("utf8"))
            link = r.headers.get("Link", "") or ""
        out += data if isinstance(data, list) else [data]
        m = re.search(r'<([^>]+)>\s*;\s*rel="next"', link)
        if not m:
            break
        url = m.group(1)
    return out


def hf_tree(repo):
    return http_json_all(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true")


def free_bytes(folder):
    p = os.path.abspath(folder)
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return shutil.disk_usage(p).free


# ---------------------------------------------------------------- загрузка файла с докачкой
def fetch(url, path, progress=None, expected=None, retries=8):
    progress = progress or (lambda d, t: None)
    part = path + ".part"
    last = None
    for attempt in range(retries):
        done = os.path.getsize(part) if os.path.exists(part) else 0
        if expected and done == expected:
            progress(done, expected)
            os.replace(part, path)
            return
        progress(done, expected or 0)
        headers = dict(UA)
        if done:
            headers["Range"] = f"bytes={done}-"
        try:
            with urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                if r.status == 206:
                    cr = r.headers.get("Content-Range", "")
                    total = int(cr.rsplit("/", 1)[1]) if "/" in cr else done + int(r.headers["Content-Length"])
                    mode = "ab"
                else:
                    done = 0
                    total = int(r.headers.get("Content-Length", 0))
                    mode = "wb"
                total = total or expected or 0
                progress(done, total)
                with open(part, mode) as f:
                    read_chunk = getattr(r, "read1", r.read)
                    while True:
                        b = read_chunk(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        done += len(b)
                        progress(done, total)
            size = os.path.getsize(part)
            if (total and size != total) or (expected and size != expected):
                raise IOError(f"получено {size} байт, ожидалось {expected or total}")
            os.replace(part, path)
            progress(size, total or expected or size)
            return
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 416 and os.path.exists(part):
                os.remove(part)
            elif e.code in (401, 403, 404):
                raise RuntimeError(f"Сервер отказал ({e.code}): {url}")
        except (OSError, socket.timeout) as e:
            last = e
        time.sleep(min(2 * (attempt + 1), 15))
    raise RuntimeError(f"Не удалось скачать {url}: {last}")


# ---------------------------------------------------------------- модель и mmproj (для VL)
def _group_key(p):
    return re.sub(r"-\d{5}-of-\d{5}", "", p)


def _file_info(e):
    return {
        "path": e["path"],
        "name": os.path.basename(e["path"]),
        "size": (e.get("lfs") or {}).get("size") or e.get("size"),
        "oid": (e.get("lfs") or {}).get("oid") or e.get("oid") or "",
    }


def pick_mmproj_file(tree):
    """Выбирает лучший mmproj GGUF для мультимодальной модели (предпочитает F16/BF16/Q8_0)."""
    mm = [e for e in tree if e.get("type") == "file" and e["path"].lower().endswith(".gguf")
          and "mmproj" in e["path"].lower()]
    if not mm:
        return None
    for pref in ("f16", "bf16", "q8_0"):
        for e in mm:
            if pref in e["path"].lower():
                return _file_info(e)
    return _file_info(sorted(mm, key=lambda x: x["path"])[0])


def pick_model_files(tree, quant, need_mmproj=False):
    """Из списка файлов репозитория выбирает GGUF нужного кванта (+ mmproj для VL при need_mmproj=True)."""
    ggufs = [e for e in tree if e.get("type") == "file" and e["path"].lower().endswith(".gguf")
             and "mmproj" not in e["path"].lower() and not any(part.lower() in ("mtp","engram") for part in e["path"].split("/")[:-1])]
    pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(quant) + r"(?![A-Za-z0-9])", re.I)
    sel = [e for e in ggufs if pat.search(e["path"])]
    if not sel:
        have = sorted({_group_key(os.path.basename(e["path"])) for e in ggufs})
        raise RuntimeError(f"В репозитории нет GGUF с квантом {quant}. Доступно: {', '.join(have[:15])}")
    groups = {}
    for e in sel:
        groups.setdefault(_group_key(e["path"]), []).append(e)
    exact = [k for k in groups if k.split("/")[0].lower() == quant.lower()]
    key = sorted(exact or groups, key=lambda k: (len(k), k))[0]
    out = sorted(groups[key], key=lambda e: e["path"])
    files = [_file_info(e) for e in out]
    # Verify complete contiguous split GGUF, for every quantization and model size.
    shards=[re.search(r"-(\d{5})-of-(\d{5})\.gguf$", f['name'], re.I) for f in files]
    if any(shards):
        if not all(shards):raise RuntimeError('Смешаны отдельный GGUF и части модели')
        counts={int(m[2]) for m in shards}
        if counts!={len(files)} or sorted(int(m[1]) for m in shards)!=list(range(1,len(files)+1)):
            raise RuntimeError('Неполный комплект частей GGUF')
    if need_mmproj:
        mm = pick_mmproj_file(tree)
        if not mm:
            raise RuntimeError("Не найден mmproj для VL")
        if mm:
            mm["is_mmproj"] = True
            files.append(mm)
    return files


def _manifest(folder):
    try:
        with open(os.path.join(folder, "model.json"), encoding="utf8") as f:
            return json.load(f)
    except Exception:
        return None


def _gguf_ok(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"GGUF"
    except Exception:
        return False


def model_ready(folder):
    m = _manifest(folder)
    if not m or not m.get("files"):
        return False
    for f in m["files"]:
        p = os.path.join(folder, f["name"])
        if not os.path.exists(p) or (f.get("size") and os.path.getsize(p) != f["size"]) or not _gguf_ok(p):
            return False
    return True


def model_matches(folder, repo, quant):
    m = _manifest(folder) or {}
    return (model_ready(folder) and isinstance(repo,str) and isinstance(quant,str)
            and str(m.get("repo", "")).casefold() == repo.casefold()
            and str(m.get("quant", "")).casefold() == quant.casefold())


def model_path(folder):
    m = _manifest(folder)
    mains = [f["name"] for f in m["files"] if not f.get("is_mmproj") and "mmproj" not in f["name"].lower()]
    return os.path.join(folder, sorted(mains)[0])


def mmproj_path(folder):
    m = _manifest(folder)
    if not m:
        return None
    for f in m.get("files", []):
        if f.get("is_mmproj") or "mmproj" in f["name"].lower():
            p = os.path.join(folder, f["name"])
            if os.path.exists(p):
                return p
    return None


def model_size(repo, quant, need_mmproj=False):
    files = pick_model_files(hf_tree(repo), quant, need_mmproj=need_mmproj)
    return sum(f["size"] or 0 for f in files)


def _write_manifest(folder, repo, quant, files):
    manifest_path = os.path.join(folder, "model.json")
    with open(manifest_path + ".tmp", "w", encoding="utf8") as fh:
        json.dump({
            "repo": repo,
            "quant": quant,
            "updated_at": time.time(),
            "files": [{
                "name": f["name"],
                "size": f["size"],
                "oid": f.get("oid", ""),
                "is_mmproj": bool(f.get("is_mmproj")),
            } for f in files]
        }, fh, ensure_ascii=False, indent=2)
    os.replace(manifest_path + ".tmp", manifest_path)


def cleanup_old_text(folder, keep=(), log=print, retire=False):
    """Only manifest-owned text GGUFs; never remove VL, engines or arbitrary files."""
    m = _manifest(folder) or {}
    if not m.get("files") or any(f.get("is_mmproj") or "mmproj" in f.get("name", "").lower() for f in m["files"]):
        return False
    if retire and m.get("repo") not in ("unsloth/Qwen3-14B-GGUF", "unsloth/Qwen4-35B-A3B-GGUF"):
        return False
    for f in m["files"]:
        name = f.get("name", "")
        if name in keep or not name.lower().endswith(".gguf") or os.path.basename(name) != name:
            continue
        for suffix in ("", ".part", ".new", ".new.part"):
            path = os.path.join(folder, name + suffix)
            if os.path.isfile(path):
                os.remove(path)
                log("Удалён старый текстовый файл: " + path)
    if retire:
        os.remove(os.path.join(folder, "model.json"))
    return True


def ensure_model(folder, repo, quant, need_mmproj=False, progress=None, log=print):
    os.makedirs(folder, exist_ok=True)
    if model_ready(folder):
        m = _manifest(folder) or {}
        if m.get("repo") == repo and m.get("quant") == quant:
            log(f"модель {repo} [{quant}] уже скачана")
            return
    tree = hf_tree(repo)
    files = pick_model_files(tree, quant, need_mmproj=need_mmproj)
    remaining = sum(max(0, (f["size"] or 0) - (os.path.getsize(os.path.join(folder, f["name"]) + ".part") if os.path.exists(os.path.join(folder, f["name"]) + ".part") else 0)) for f in files if not (os.path.isfile(os.path.join(folder, f["name"])) and os.path.getsize(os.path.join(folder, f["name"])) == f["size"] and _gguf_ok(os.path.join(folder, f["name"]))))
    if free_bytes(folder) < remaining + 512 * 1024**2:
        raise RuntimeError("Недостаточно места для загрузки модели")
    initial = {}
    for f in files:
        path = os.path.join(folder, f["name"])
        initial[f["name"]] = (f["size"] if os.path.isfile(path) and os.path.getsize(path) == f["size"] and _gguf_ok(path)
                              else partial_size(path, f["size"]))
    progress = combined_progress([(f["name"], f["size"]) for f in files], progress, initial)
    for f in files:
        path = os.path.join(folder, f["name"])
        if os.path.exists(path) and os.path.getsize(path) == f["size"] and _gguf_ok(path):
            log(f"уже есть: {f['name']}")
            continue
        log(f"скачиваю {f['name']} ({(f['size'] or 0) / 1e9:.1f} ГБ)")
        url = f"https://huggingface.co/{repo}/resolve/main/{urllib.parse.quote(f['path'])}"
        fetch(url, path, (lambda d, t, n=f["name"]: progress(n, d, t)) if progress else None, expected=f["size"])
        if not _gguf_ok(path):
            os.remove(path)
            raise RuntimeError(f"{f['name']} скачан, но не является GGUF")
    _write_manifest(folder, repo, quant, files)
    log("модель готова: " + folder)


# ---------------------------------------------------------------- автообновление раз в 3 дня
def should_check_updates(last_check_ts, days=3, force=False):
    if force or not last_check_ts:
        return True
    return (time.time() - float(last_check_ts)) >= float(days) * 86400


def update_model_if_newer(folder, repo, quant, need_mmproj=False, progress=None, log=print):
    """Проверяет новые версии GGUF/mmproj в репозитории. Если файлы обновились — скачивает новые,
    перезаписывает манифест и сохраняет старые файлы с отличающимися именами. Возвращает True, если было обновление."""
    manifest = _manifest(folder) or {}
    old_files = [f.get("name") for f in manifest.get("files", []) if f.get("name")]
    local_sig = [(f.get("name"), f.get("size"), f.get("oid", "")) for f in manifest.get("files", [])]

    tree = hf_tree(repo)
    remote_files = pick_model_files(tree, quant, need_mmproj=need_mmproj)
    remote_sig = [(f["name"], f["size"], f.get("oid", "")) for f in remote_files]

    if model_ready(folder) and manifest.get("repo") == repo and manifest.get("quant") == quant and local_sig == remote_sig:
        log(f"обновление не требуется: {repo} [{quant}] актуальна")
        return False

    log(f"найдена новая версия {repo} [{quant}], начинаю загрузку и перезапись…")
    os.makedirs(folder, exist_ok=True)
    new_names = {f["name"] for f in remote_files}
    progress = combined_progress([(f["name"], f["size"]) for f in remote_files], progress,
                                 {f["name"]: partial_size(os.path.join(folder, f["name"]) + ".new", f["size"]) for f in remote_files})
    for f in remote_files:
        target = os.path.join(folder, f["name"])
        tmp_target = target + ".new"
        url = f"https://huggingface.co/{repo}/resolve/main/{urllib.parse.quote(f['path'])}"
        fetch(url, tmp_target, (lambda d, t, n=f["name"]: progress(n, d, t)) if progress else None, expected=f["size"])
        if not _gguf_ok(tmp_target):
            os.remove(tmp_target)
            raise RuntimeError(f"Новый файл {f['name']} повреждён (не GGUF)")
    # All shards must be downloaded before replacing any existing shard.
    for f in remote_files:
        target = os.path.join(folder, f["name"])
        os.replace(target + ".new", target)

    _write_manifest(folder, repo, quant, remote_files)

    return True


# Only the versioned bundled Vulkan engine is accepted in this release.
def resolve_backend(setting):
    return "vulkan"


def find_llama_server(folder):
    exe=os.path.join(folder,"llama-server.exe" if os.name=="nt" else "llama-server")
    return exe if os.path.isfile(exe) else None
