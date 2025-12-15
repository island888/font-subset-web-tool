import os
import subprocess
import tempfile
from pathlib import Path
from flask import Flask, request, render_template, send_from_directory, redirect, url_for, flash
from werkzeug.utils import secure_filename
from fontTools.ttLib import TTFont
import requests

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "output"
COMMON_LIST_PATH = BASE_DIR / "common_cn_3500_plus_symbols.txt"

UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev")

ALLOWED_EXT = {".ttf", ".otf", ".woff", ".woff2"}

def ensure_common_list():
    if COMMON_LIST_PATH.exists():
        return
    url = "https://raw.githubusercontent.com/wy-luke/All-Chinese-Character-Set/main/3500%2Bsymbols.txt"
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    COMMON_LIST_PATH.write_text(resp.text, encoding="utf-8")

ASCII_PUNCT = " !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
FULLWIDTH_UPPER = [chr(c) for c in range(0xFF21, 0xFF3B)]
FULLWIDTH_LOWER = [chr(c) for c in range(0xFF41, 0xFF5B)]
FULLWIDTH_DIGITS = [chr(c) for c in range(0xFF10, 0xFF1A)]
CJK_PUNCT = [
    0x3000, 0x3001, 0x3002, 0xFF0C, 0xFF0E, 0xFF1A, 0xFF1B, 0xFF1F, 0xFF01,
    0xFF08, 0xFF09, 0x2014, 0xFF0D, 0xFF1D, 0x300C, 0x300D, 0x300E, 0x300F
]
CJK_PUNCT_CHARS = "".join(chr(c) for c in CJK_PUNCT)

def build_text_set(include_ascii=True, include_fullwidth=False, include_cjk_punct=True, extra_text=""):
    chars = set()
    if include_ascii:
        chars.update(chr(c) for c in range(0x30, 0x3A))  # digits
        chars.update(chr(c) for c in range(0x41, 0x5B))  # A-Z
        chars.update(chr(c) for c in range(0x61, 0x7B))  # a-z
        chars.update(list(ASCII_PUNCT))
    if include_fullwidth:
        chars.update(FULLWIDTH_UPPER)
        chars.update(FULLWIDTH_LOWER)
        chars.update(FULLWIDTH_DIGITS)
    if include_cjk_punct:
        chars.update(list(CJK_PUNCT_CHARS))
    if extra_text:
        chars.update(list(extra_text))
    return "".join(sorted(chars))

def font_intersection_text(font_path, text):
    try:
        ttf = TTFont(font_path)
        cmap = set(ttf.getBestCmap().keys())
        return "".join(ch for ch in text if ord(ch) in cmap)
    except Exception:
        return ""

def subset_with_text(input_path, output_path, text):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
        tf.write(text)
        tf_path = tf.name
    try:
        cmd = [
            "python3", "-m", "fontTools.subset",
            str(input_path),
            f"--output-file={output_path}",
            f"--text-file={tf_path}",
            "--layout-features=*",
            "--name-IDs=*",
            "--no-hinting"
        ]
        res = subprocess.run(cmd, check=True, capture_output=True, text=True)
        return res.stdout
    finally:
        try:
            os.unlink(tf_path)
        except Exception:
            pass

def font_stats(path):
    try:
        ttf = TTFont(path)
        num = ttf["maxp"].numGlyphs if "maxp" in ttf else len(ttf.getGlyphOrder())
    except Exception:
        num = 0
    size = os.path.getsize(path)
    return num, size

@app.route("/", methods=["GET"])
def index():
    ensure_common_list()
    return render_template("index.html")

@app.route("/subset", methods=["POST"])
def subset():
    ensure_common_list()
    uploaded = request.files.get("fontfile")
    mode = request.form.get("mode", "common")
    include_ascii = request.form.get("include_ascii") == "on"
    include_fullwidth = request.form.get("include_fullwidth") == "on"
    include_cjk_punct = request.form.get("include_cjk_punct") == "on"
    corpus_text = request.form.get("corpus_text", "")

    if not uploaded or uploaded.filename == "":
        flash("请上传字体文件")
        return redirect(url_for("index"))

    orig_name = uploaded.filename
    ext = Path(orig_name).suffix.lower()
    if ext in {".ttc", ".otc"}:
        flash("暂不支持字体合集（ttc/otc）。请上传 ttf/otf/woff/woff2 单字体。")
        return redirect(url_for("index"))
    if ext not in ALLOWED_EXT:
        flash("不支持的文件类型。请上传 ttf/otf/woff/woff2。")
        return redirect(url_for("index"))

    fname = secure_filename(orig_name)
    if not fname or Path(fname).suffix.lower() != ext:
        fname = f"uploaded_font{ext}"
    in_path = UPLOAD_DIR / fname
    uploaded.save(in_path)

    base_name = Path(fname).stem
    out_name = f"{base_name}.subset{ext}"
    out_path = OUTPUT_DIR / out_name

    common_text = COMMON_LIST_PATH.read_text(encoding="utf-8") if COMMON_LIST_PATH.exists() else ""

    if mode == "common":
        text = build_text_set(include_ascii=True if include_ascii else False,
                              include_fullwidth=include_fullwidth,
                              include_cjk_punct=include_cjk_punct,
                              extra_text=common_text)
    else:
        text = build_text_set(include_ascii=include_ascii,
                              include_fullwidth=include_fullwidth,
                              include_cjk_punct=include_cjk_punct,
                              extra_text=corpus_text)

    text_intersection = font_intersection_text(in_path, text)
    if not text_intersection.strip():
        flash("所选保留字符与字体无交集，子集字符集为空。请更换模式或勾选 ASCII/标点后重试。")
        return redirect(url_for("index"))
    try:
        subset_with_text(in_path, out_path, text_intersection)
    except subprocess.CalledProcessError as e:
        msg = e.stderr or str(e)
        flash(f"子集失败：{msg}")
        return redirect(url_for("index"))
    except Exception as e:
        flash(f"处理失败：{e}")
        return redirect(url_for("index"))

    in_num, in_size = font_stats(in_path)
    out_num, out_size = font_stats(out_path)
    return render_template("result.html",
                           input_name=fname,
                           output_name=out_name,
                           in_num=in_num, in_size=in_size,
                           out_num=out_num, out_size=out_size)

@app.route("/download/<path:filename>")
def download(filename):
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=True)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
