#!/usr/bin/env python3
"""
Montagem do vídeo a partir do roteiro (seção `montagem` de
campanhas/<campanha>/roteiros/<nome>.yaml).
Sem custo de API: só ffmpeg + Pillow + Edge headless (para os SVGs da marca).

Gera em campanhas/<campanha>/saida/<nome>/montagem/:
  corte-bruto.mp4          vídeo completo, 1080x1920, com textos e assinatura, sem trilha
  capcut/NN-<cena>.mp4     cada trecho já cortado e com cor, SEM texto (para montar com música)
  capcut/NN-<cena>.png     o texto da cena em PNG transparente (sobrepor no CapCut)
  capcut/05-assinatura.mp4 a cena 5 animada
  assinatura.jpg           o quadro final da assinatura, em imagem

Uso (a campanha pode ser o nome completo ou só o número):
  python montar.py 001 fora-da-lei
  python montar.py 001 fora-da-lei --sem-texto   # sem os textos das cenas; mantém a assinatura
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import gerar as g

RAIZ = Path(__file__).resolve().parent
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")

PRETO_ASFALTO = "#141414"
BRANCO_GIZ = "#F4F1EA"
CINZA_CONCRETO = "#9A978F"
BEGE_COURO = "#C8B08A"


def ff(*args: str) -> None:
    cmd = ["ffmpeg", "-v", "error", "-y", *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou:\n{' '.join(cmd)}\n{r.stderr[-2000:]}")


def duracao(video: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(video)], capture_output=True, text=True)
    return float(r.stdout.strip())


X264 = ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p"]


# ---------------------------------------------------------------- trechos

def cortar_trecho(clipe: Path, partes: list, m: dict, destino: Path, fade_out: float = 0) -> None:
    """Corta as partes, ajusta velocidade, escala, aplica a cor e junta."""
    grade = " ".join(m["grade"].split())
    tmp = []
    for i, (ini, fim, vel) in enumerate(partes):
        p = destino.with_name(f"{destino.stem}_p{i}.mp4")
        vf = (f"setpts=(PTS-STARTPTS)/{vel},fps={m['fps']},"
              f"scale={m['largura']}:{m['altura']}:flags=lanczos,{grade}")
        ff("-ss", str(ini), "-t", str(fim - ini), "-i", str(clipe), "-vf", vf, "-an", *X264, str(p))
        tmp.append(p)
    lista = destino.with_suffix(".txt")
    lista.write_text("".join(f"file '{p.name}'\n" for p in tmp), encoding="utf-8")
    if fade_out:
        bruto = destino.with_name(destino.stem + "_sf.mp4")
        ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(bruto))
        d = duracao(bruto)
        ff("-i", str(bruto), "-vf", f"fade=out:st={d - fade_out:.3f}:d={fade_out}", "-an", *X264, str(destino))
        bruto.unlink()
    else:
        ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(destino))
    lista.unlink()
    for p in tmp:
        p.unlink()


def camera_em_foto(foto: Path, cam: dict, m: dict, destino: Path, fade_out: float = 0) -> None:
    """Movimento de câmera sobre o keyframe (sem IA): aproximação suave até o foco.
    cam: {duracao: 4, zoom: [1.0, 1.35], foco: [x, y]}  (foco em fração da imagem)"""
    W, H, fps = m["largura"], m["altura"], m["fps"]
    n = round(float(cam.get("duracao", 4)) * fps)
    zi, zf = cam.get("zoom", [1.0, 1.3])
    fx, fy = cam.get("foco", [0.5, 0.5])
    grade = " ".join(m["grade"].split())
    k = 3  # trabalha em 3x a resolução final para o movimento não tremer
    ease = f"(1-cos(PI*on/{n}))/2"
    vf = (f"scale={W * k}:{H * k}:force_original_aspect_ratio=increase:flags=lanczos,crop={W * k}:{H * k},"
          f"zoompan=z='{zi}+({zf}-{zi})*{ease}':"
          f"x='max(0,min(iw-iw/zoom,{fx}*iw-iw/zoom/2))':"
          f"y='max(0,min(ih-ih/zoom,{fy}*ih-ih/zoom/2))':d={n}:s={W}x{H}:fps={fps},{grade}")
    if fade_out:
        vf += f",fade=out:st={n / fps - fade_out:.3f}:d={fade_out}"
    ff("-loop", "1", "-i", str(foto), "-vf", vf, "-frames:v", str(n), "-an", *X264, str(destino))


def png_texto(texto: str, m: dict, destino: Path) -> None:
    """Texto em Branco Giz com sombra suave, PNG transparente do tamanho do vídeo."""
    W, H = m["largura"], m["altura"]
    tam = m["texto_tamanho"]
    fonte = ImageFont.truetype(str(RAIZ / m["texto_fonte"]), tam)
    medir = ImageDraw.Draw(Image.new("L", (1, 1)))
    while medir.textlength(texto, font=fonte) > W * 0.84 and tam > 40:
        tam -= 4
        fonte = ImageFont.truetype(str(RAIZ / m["texto_fonte"]), tam)
    cx, cy = W // 2, int(H * m["texto_y"])

    # faixa escura suave atrás do texto: some nas cenas escuras, garante leitura no bege
    larg = medir.textlength(texto, font=fonte)
    faixa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(faixa).rounded_rectangle(
        [cx - larg / 2 - 60, cy - tam * 0.75, cx + larg / 2 + 60, cy + tam * 0.75],
        radius=int(tam * 0.75), fill=(20, 20, 20, 120))
    faixa = faixa.filter(ImageFilter.GaussianBlur(40))
    sombra = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sombra).text((cx, cy + 4), texto, font=fonte, fill=(10, 10, 10, 210), anchor="mm")
    sombra = sombra.filter(ImageFilter.GaussianBlur(12))
    camada = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(camada).text((cx, cy), texto, font=fonte, fill=BRANCO_GIZ, anchor="mm")
    Image.alpha_composite(Image.alpha_composite(faixa, sombra), camada).save(destino)


def aplicar_texto(video: Path, png: Path, destino: Path) -> None:
    d = duracao(video)
    filtro = (f"[1:v]format=rgba,fade=in:st=0.2:d=0.35:alpha=1,"
              f"fade=out:st={max(d - 0.45, 0.6):.3f}:d=0.3:alpha=1[t];[0:v][t]overlay=0:0")
    ff("-i", str(video), "-loop", "1", "-t", f"{d:.3f}", "-i", str(png),
       "-filter_complex", filtro, "-an", *X264, str(destino))


# ---------------------------------------------------------------- assinatura

def svg_recolorido(caminho: Path, regras: str, troca: dict[str, str] | None = None) -> str:
    import base64
    s = caminho.read_text(encoding="utf-8")
    for a, b in (troca or {}).items():
        s = s.replace(a, b)
    s = s.replace("</style>", regras + "</style>", 1)
    return "data:image/svg+xml;base64," + base64.b64encode(s.encode()).decode()


def render_html(html: str, destino: Path, m: dict, pasta_tmp: Path) -> None:
    pagina = pasta_tmp / (destino.stem + ".html")
    pagina.write_text(html, encoding="utf-8")
    W, H = m["largura"], m["altura"]
    subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--force-device-scale-factor=1", f"--window-size={W},{H}",
                    f"--screenshot={destino}", pagina.as_uri()], capture_output=True, timeout=120)
    im = Image.open(destino).convert("RGB")
    if im.size != (W, H):  # garante o tamanho exato
        fundo = Image.new("RGB", (W, H), PRETO_ASFALTO)
        fundo.paste(im.crop((0, 0, min(W, im.width), min(H, im.height))), (0, 0))
        im = fundo
    im.save(destino)
    pagina.unlink()


def estados_assinatura(rot: dict, m: dict, pasta: Path) -> list[Path]:
    a = rot["assinatura"]
    lettering = svg_recolorido(RAIZ / a["lettering"], f".cls-1{{fill:{BRANCO_GIZ}}}",
                              {"fill: #fff": f"fill: {PRETO_ASFALTO}"})
    # .cls-1 = SVG exportado do Illustrator; fill="#ffffff" = versão negativa convertida do .ai
    macaco = svg_recolorido(RAIZ / a["selo"], f".cls-1{{fill:{BEGE_COURO}}}",
                            {'fill="#ffffff"': f'fill="{BEGE_COURO}"'})
    corm = (g.MARCA / "fonts/Cormorant_Garamond/static/CormorantGaramond-Italic.ttf").as_uri()
    grot = (g.MARCA / "fonts/Space_Grotesk/static/SpaceGrotesk-Regular.ttf").as_uri()

    def html(n: int) -> str:
        vis = lambda k: "visible" if n >= k else "hidden"  # noqa: E731
        return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:Corm;src:url('{corm}')}}
@font-face{{font-family:Grot;src:url('{grot}')}}
html,body{{margin:0;width:{m['largura']}px;height:{m['altura']}px;background:{PRETO_ASFALTO};overflow:hidden}}
.wrap{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;
  padding-bottom:180px;box-sizing:border-box}}
.macaco{{height:230px;visibility:{vis(1)}}}
.lettering{{width:780px;margin-top:64px;visibility:{vis(2)}}}
.frase{{font-family:Corm;font-style:italic;font-size:66px;color:{BRANCO_GIZ};margin-top:46px;visibility:{vis(3)}}}
.site{{font-family:Grot;font-size:40px;letter-spacing:.12em;color:{BEGE_COURO};margin-top:34px;visibility:{vis(3)}}}
</style></head><body><div class="wrap">
<img class="macaco" src="{macaco}"><img class="lettering" src="{lettering}">
<div class="frase">{a['frase']}</div><div class="site">{a['site']}</div>
</div></body></html>"""

    saidas = []
    for n in range(0, 4):
        p = pasta / f"assinatura_estado{n}.png"
        render_html(html(n), p, m, pasta)
        saidas.append(p)
    return saidas


def video_assinatura(estados: list[Path], dur: float, m: dict, destino: Path) -> None:
    """Preto -> macaco -> lettering -> frase/site, em fades escalonados."""
    tempos = [0.35, 0.9, 0.8]          # quanto cada estado fica antes do próximo começar
    fade = 0.45
    entradas = []
    for est in estados:  # todas longas o bastante; o trim final corta no tempo exato
        entradas += ["-loop", "1", "-t", f"{dur:.3f}", "-framerate", str(m["fps"]), "-i", str(est)]
    off1 = tempos[0]
    off2 = off1 + tempos[1]
    off3 = off2 + tempos[2]
    filtro = (f"[0:v][1:v]xfade=transition=fade:duration={fade}:offset={off1}[a];"
              f"[a][2:v]xfade=transition=fade:duration={fade}:offset={off2}[b];"
              f"[b][3:v]xfade=transition=fade:duration={fade}:offset={off3},"
              f"trim=duration={dur},format=yuv420p[v]")
    ff(*entradas, "-filter_complex", filtro, "-map", "[v]", "-r", str(m["fps"]), *X264, str(destino))


# ---------------------------------------------------------------- principal

def main() -> int:
    posicionais = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(posicionais) < 2:
        print(__doc__)
        return 1
    camp = g.achar_campanha(posicionais[0])
    nome = posicionais[1]
    sem_texto = "--sem-texto" in sys.argv[1:]
    caminho = camp / "roteiros" / f"{nome}.yaml"
    if not caminho.exists():
        print(f"Roteiro não encontrado: {caminho.relative_to(RAIZ)}")
        return 1
    rot = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    m = rot["montagem"]
    base = camp / "saida" / nome
    pasta = base / "montagem"
    capcut = pasta / "capcut"
    capcut.mkdir(parents=True, exist_ok=True)

    finais = []
    for i, t in enumerate(m["trechos"], 1):
        cena = rot["cenas"][t["cena"]]
        limpo = capcut / f"{i:02d}-{t['cena']}.mp4"
        if "camera" in t:  # movimento de câmera sobre o keyframe aprovado, sem vídeo de IA
            kf = next((base / "keyframes" / t["cena"]).glob(f"{cena['aprovado']}.*"))
            print(f"[{i}] {t['cena']} câmera sobre {kf.name} {t['camera']}")
            camera_em_foto(kf, t["camera"], m, limpo, t.get("fade_out", 0))
        else:
            clipe = base / "clipes" / t["cena"] / f"{t['clipe']}.mp4"
            print(f"[{i}] {t['cena']} {t['clipe']} partes={t['partes']}")
            cortar_trecho(clipe, t["partes"], m, limpo, t.get("fade_out", 0))
        if cena.get("texto") and not sem_texto:
            png = capcut / f"{i:02d}-{t['cena']}.png"
            png_texto(cena["texto"], m, png)
            com_texto = pasta / f"{i:02d}-{t['cena']}-texto.mp4"
            aplicar_texto(limpo, png, com_texto)
            finais.append(com_texto)
        else:
            finais.append(limpo)
        print(f"    {duracao(finais[-1]):.2f}s")

    print("[5] assinatura")
    estados = estados_assinatura(rot, m, pasta)
    Image.open(estados[-1]).convert("RGB").save(pasta / "assinatura.jpg", quality=95, subsampling=0)
    assin = capcut / f"{len(m['trechos']) + 1:02d}-assinatura.mp4"
    video_assinatura(estados, float(rot["assinatura"]["duracao"]), m, assin)
    finais.append(assin)
    print(f"    {duracao(assin):.2f}s")

    lista = pasta / "lista.txt"
    lista.write_text("".join(f"file '{f.as_posix()}'\n" for f in finais), encoding="utf-8")
    juntos = pasta / "_juntos.mp4"
    ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(juntos))
    final = pasta / ("corte-bruto-sem-texto.mp4" if sem_texto else "corte-bruto.mp4")
    ff("-i", str(juntos), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
       "-c:v", "copy", "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(final))
    juntos.unlink()
    lista.unlink()
    print(f"\nPronto: {final.relative_to(RAIZ)} ({duracao(final):.2f}s)")
    print(f"Peças para o CapCut: {capcut.relative_to(RAIZ)}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
