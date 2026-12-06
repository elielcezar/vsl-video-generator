#!/usr/bin/env python3
"""
Gerador de imagens de catálogo: cena genérica + fotos do boné -> foto de catálogo
nos formatos definidos em config.yaml, usando a API de imagem do Gemini (Nano Banana).

Estrutura esperada (dentro da campanha, campanhas/<NNN-AAAAMMDD>/):
  entrada/cenas/<nome>.jpg            (+ opcional <nome>.txt com notas da cena)
  entrada/bones/<sku>/*.jpg           (1 a 6 fotos do boné, ângulos diferentes)
  entrada/bones/<sku>/descricao.txt   (opcional)
Saída: saida/catalogo/{brutos,finais/<formato>,manifesto.jsonl}

Uso (a campanha pode ser o nome completo ou só o número):
  python gerar.py 001 --dry-run              # mostra o que vai gerar, sem chamar a API
  python gerar.py 001 --sku bone-preto --cena modelo01 --formato feed --variacoes 3
  python gerar.py 001                        # roda tudo (todos bonés × cenas × formatos)
  python gerar.py 001 --refinalizar          # só refaz recorte/export dos brutos já gerados
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml
from PIL import Image, ImageOps

RAIZ = Path(__file__).resolve().parent
CAMPANHAS = RAIZ / "campanhas"   # uma pasta por campanha: NNN-AAAAMMDD
MARCA = RAIZ / "marca"           # identidade visual e fontes, comuns a todas as campanhas

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
MAX_FOTOS_BONE = 6  # limite seguro p/ Nano Banana Pro (o 2.1 aceita até 10)


# ------------------------------------------------------------------ utilidades

def carregar_config() -> dict:
    with open(RAIZ / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def carregar_env() -> None:
    """Lê .env simples (CHAVE=valor) sem depender de biblioteca extra."""
    env = RAIZ / ".env"
    if not env.exists():
        return
    for linha in env.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            k, v = linha.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def ler_txt(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8").strip() if caminho.exists() else "none"


def imagens_em(pasta: Path) -> list[Path]:
    return sorted(p for p in pasta.iterdir() if p.suffix.lower() in EXTS) if pasta.exists() else []


def achar_campanha(nome: str) -> Path:
    """Aceita o nome completo (001-20261206) ou só o número (001 ou 1)."""
    pastas = sorted(p for p in CAMPANHAS.iterdir() if p.is_dir()) if CAMPANHAS.exists() else []
    exata = [p for p in pastas if p.name == nome]
    if exata:
        return exata[0]
    prefixo = (nome.zfill(3) if nome.isdigit() else nome) + "-"
    achadas = [p for p in pastas if p.name.startswith(prefixo)]
    if len(achadas) == 1:
        return achadas[0]
    existentes = ", ".join(p.name for p in pastas) or "nenhuma"
    raise SystemExit(f"Campanha '{nome}' não encontrada (existentes: {existentes}). "
                     "Crie uma com: python campanha.py nova")


def pasta_bones(camp: Path) -> Path:
    return camp / "entrada" / "bones"


def listar_cenas(camp: Path) -> dict[str, Path]:
    return {p.stem: p for p in imagens_em(camp / "entrada" / "cenas")}


def listar_bones(camp: Path) -> dict[str, list[Path]]:
    raiz_bones = pasta_bones(camp)
    if not raiz_bones.exists():
        return {}
    bones = {}
    for pasta in sorted(p for p in raiz_bones.iterdir() if p.is_dir()):
        fotos = imagens_em(pasta)
        if fotos:
            bones[pasta.name] = fotos[:MAX_FOTOS_BONE]
    return bones


def preparar_imagem(caminho: Path, max_lado: int) -> dict:
    """Corrige rotação EXIF, reduz tamanho e devolve a parte no formato da API."""
    img = ImageOps.exif_transpose(Image.open(caminho))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    img.thumbnail((max_lado, max_lado), Image.LANCZOS)
    buf = io.BytesIO()
    if img.mode == "RGBA":
        img.save(buf, "PNG")
        mime = "image/png"
    else:
        img.save(buf, "JPEG", quality=92)
        mime = "image/jpeg"
    return {"type": "image", "mime_type": mime, "data": base64.b64encode(buf.getvalue()).decode()}


class SemImagem(RuntimeError):
    """A API respondeu, mas sem imagem (bloqueio ou só texto). Repetir não adianta."""


def erro_definitivo(e: Exception) -> bool:
    """True para erros que não melhoram com nova tentativa (evita pagar 3x por nada)."""
    if isinstance(e, SemImagem):
        return True
    if "limit: 0" in str(e):  # cota zero (ex.: nível gratuito sem faturamento)
        return True
    for attr in ("status_code", "code", "status"):
        valor = getattr(e, attr, None)
        if isinstance(valor, int) and 400 <= valor < 500 and valor not in (408, 429):
            return True
    return False


def extrair_imagem(resposta) -> bytes:
    """Pega os bytes da imagem gerada, tolerando variações no formato da resposta."""
    out = getattr(resposta, "output_image", None)
    if out is not None and getattr(out, "data", None):
        return base64.b64decode(out.data)

    # Fallback: percorre steps/content procurando um bloco de imagem
    def procurar(obj, profundidade=0):
        if obj is None or profundidade > 6:
            return None
        if isinstance(obj, (list, tuple)):
            for item in obj:
                achou = procurar(item, profundidade + 1)
                if achou:
                    return achou
            return None
        tipo = getattr(obj, "type", None) or (obj.get("type") if isinstance(obj, dict) else None)
        dados = getattr(obj, "data", None) or (obj.get("data") if isinstance(obj, dict) else None)
        if tipo == "image" and dados:
            return dados
        for attr in ("steps", "content", "outputs", "output"):
            filho = getattr(obj, attr, None) if not isinstance(obj, dict) else obj.get(attr)
            achou = procurar(filho, profundidade + 1)
            if achou:
                return achou
        return None

    dados = procurar(resposta)
    if not dados:
        raise SemImagem("A resposta não trouxe imagem (pode ter sido bloqueada por segurança "
                           "ou o modelo respondeu só texto). Resposta: " + str(resposta)[:500])
    return base64.b64decode(dados) if isinstance(dados, str) else dados


def finalizar(bruto: Path, destino: Path, largura: int, altura: int, ext: str, qualidade: int) -> None:
    """Recorta no centro para a proporção exata e redimensiona para o tamanho final."""
    img = Image.open(bruto).convert("RGB")
    img = ImageOps.fit(img, (largura, altura), Image.LANCZOS, centering=(0.5, 0.4))
    destino.parent.mkdir(parents=True, exist_ok=True)
    if ext == "webp":
        img.save(destino, "WEBP", quality=qualidade, method=6)
    else:
        img.save(destino, "JPEG", quality=qualidade, optimize=True, progressive=True)


# ------------------------------------------------------------------ geração

def ler_uso(resposta) -> dict:
    """Extrai as contagens de tokens da resposta (o que a Google efetivamente cobra)."""
    uso = getattr(resposta, "usage", None)
    if uso is None:
        return {}
    d = uso.model_dump(exclude_none=True) if hasattr(uso, "model_dump") else dict(uso)
    saida_img = sum(m.get("tokens", 0) for m in d.get("output_tokens_by_modality", [])
                    if str(m.get("modality", "")).lower() == "image")
    total_saida = d.get("total_output_tokens", 0) or 0
    return {
        "entrada": d.get("total_input_tokens", 0) or 0,
        "saida_imagem": saida_img,
        "saida_texto": max(total_saida - saida_img, 0),
        "pensamento": d.get("total_thought_tokens", 0) or 0,
    }


def estimar_custo(uso: dict, modelo: str, precos: dict) -> float | None:
    """Custo em US$ a partir dos tokens e da tabela de preços do config (US$ por 1M tokens)."""
    p = precos.get(modelo)
    if not p or not uso:
        return None
    return round((uso["entrada"] * p["entrada"]
                  + uso["saida_imagem"] * p["saida_imagem"]
                  + (uso["saida_texto"] + uso["pensamento"]) * p["saida_texto"]) / 1_000_000, 5)


def gerar(client, cfg: dict, prompt: str, partes: list[dict], aspect: str) -> tuple[bytes, dict]:
    ultimo_erro = None
    for tentativa in range(1, cfg.get("tentativas", 3) + 1):
        try:
            resp = client.interactions.create(
                model=cfg["modelo"],
                input=[{"type": "text", "text": prompt}, *partes],
                response_format={
                    "type": "image",
                    "aspect_ratio": aspect,
                    "image_size": cfg.get("resolucao", "2K"),
                },
                timeout=cfg.get("timeout_s", 180),
            )
            return extrair_imagem(resp), ler_uso(resp)
        except Exception as e:  # noqa: BLE001
            ultimo_erro = e
            if erro_definitivo(e):
                raise
            espera = 5 * tentativa
            print(f"    ! erro (tentativa {tentativa}): {e}. Aguardando {espera}s...")
            time.sleep(espera)
    raise RuntimeError(f"Falhou após {cfg.get('tentativas', 3)} tentativas: {ultimo_erro}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Gera imagens de catálogo de bonés com IA.")
    ap.add_argument("campanha", help="pasta em campanhas/ (ex.: 001 ou 001-20261206)")
    ap.add_argument("--sku", help="só este boné (nome da pasta em entrada/bones)")
    ap.add_argument("--cena", help="só esta cena (nome do arquivo sem extensão)")
    ap.add_argument("--formato", help="só este formato (ex.: feed, story, loja)")
    ap.add_argument("--variacoes", type=int, help="sobrescreve 'variacoes' do config")
    ap.add_argument("--modelo", help="sobrescreve 'modelo' do config")
    ap.add_argument("--dry-run", action="store_true", help="lista o que seria gerado e sai")
    ap.add_argument("--force", action="store_true", help="regera mesmo se o arquivo já existir")
    ap.add_argument("--refinalizar", action="store_true", help="refaz só o recorte/export dos brutos")
    args = ap.parse_args()

    camp = achar_campanha(args.campanha)
    saida_brutos = camp / "saida" / "catalogo" / "brutos"
    saida_finais = camp / "saida" / "catalogo" / "finais"
    manifesto = camp / "saida" / "catalogo" / "manifesto.jsonl"
    cfg = carregar_config()
    if args.modelo:
        cfg["modelo"] = args.modelo
    n_var = args.variacoes or cfg.get("variacoes", 1)
    ext = cfg["saida"].get("extensao", "jpg")
    qualidade = cfg["saida"].get("qualidade", 90)

    cenas = listar_cenas(camp)
    bones = listar_bones(camp)
    formatos = cfg["formatos"]

    if args.cena:
        cenas = {k: v for k, v in cenas.items() if k == args.cena}
    if args.sku:
        bones = {k: v for k, v in bones.items() if k == args.sku}
    if args.formato:
        formatos = {k: v for k, v in formatos.items() if k == args.formato}

    if not cenas or not bones or not formatos:
        print(f"Nada para gerar. Confira {camp.name}/entrada/cenas, entrada/bones/<sku>/ e os filtros.")
        return 1

    # Monta a fila de trabalhos
    fila = []
    for sku, fotos in bones.items():
        for cena_nome, cena_path in cenas.items():
            for fmt_nome, fmt in formatos.items():
                for v in range(1, n_var + 1):
                    nome = f"{sku}__{cena_nome}__{fmt_nome}__v{v}"
                    fila.append((sku, fotos, cena_nome, cena_path, fmt_nome, fmt, nome))

    print(f"Campanha: {camp.name}")
    print(f"Modelo: {cfg['modelo']} | resolução {cfg.get('resolucao')} | {len(fila)} imagem(ns) na fila")

    if args.refinalizar:
        for sku, _, cena_nome, _, fmt_nome, fmt, nome in fila:
            bruto = saida_brutos / f"{nome}.png"
            if bruto.exists():
                finalizar(bruto, saida_finais / fmt_nome / f"{nome}.{ext}",
                          fmt["largura"], fmt["altura"], ext, qualidade)
                print(f"  ✓ refinalizado {nome}")
        return 0

    if args.dry_run:
        for item in fila:
            sku, fotos, cena_nome, _, fmt_nome, fmt, nome = item
            existe = " (já existe, pula)" if (saida_brutos / f"{nome}.png").exists() and not args.force else ""
            print(f"  - {nome}  [{fmt['aspect_ratio']} -> {fmt['largura']}x{fmt['altura']}, "
                  f"{len(fotos)} foto(s) do boné]{existe}")
        return 0

    carregar_env()
    if not os.environ.get("GEMINI_API_KEY"):
        print("Defina GEMINI_API_KEY no arquivo .env (veja .env.example).")
        return 1

    try:
        from google import genai
    except ImportError:
        print("Instale as dependências: pip install -r requirements.txt")
        return 1
    # Sem tentativas automáticas do SDK: ele respeita Retry-After e pode ficar minutos
    # parado em silêncio num 429. As tentativas ficam no laço de gerar(), visíveis.
    client = genai.Client(http_options={"retry_options": {"attempts": 1}})
    if not hasattr(client, "interactions"):
        print("Sua versão do google-genai é antiga. Rode: pip install -U google-genai")
        return 1

    saida_brutos.mkdir(parents=True, exist_ok=True)
    max_lado = cfg.get("max_lado_entrada", 2048)
    cache_partes: dict[str, list[dict]] = {}
    ok = falhas = pulados = 0
    custo_total = 0.0
    precos = cfg.get("precos", {})

    for i, (sku, fotos, cena_nome, cena_path, fmt_nome, fmt, nome) in enumerate(fila, 1):
        bruto = saida_brutos / f"{nome}.png"
        final = saida_finais / fmt_nome / f"{nome}.{ext}"
        if bruto.exists() and not args.force:
            pulados += 1
            continue

        print(f"[{i}/{len(fila)}] {nome}")
        chave = f"{sku}|{cena_nome}"
        if chave not in cache_partes:
            cache_partes[chave] = [preparar_imagem(cena_path, max_lado)] + \
                                  [preparar_imagem(f, max_lado) for f in fotos]

        prompt = cfg["prompt"].format(
            descricao=ler_txt(pasta_bones(camp) / sku / "descricao.txt"),
            extra_cena=ler_txt(cena_path.with_suffix(".txt")),
            n_fotos=len(fotos),
        )

        inicio = time.time()
        try:
            dados, uso = gerar(client, cfg, prompt, cache_partes[chave], fmt["aspect_ratio"])
        except Exception as e:  # noqa: BLE001
            falhas += 1
            print(f"    ✗ {e}")
            if "limit: 0" in str(e):
                print("\nA cota deste modelo na sua chave é ZERO (nível gratuito não gera imagem).\n"
                      "Ative o faturamento no projeto: https://aistudio.google.com/ (Billing) "
                      "e rode de novo.")
                return 1
            continue

        bruto.write_bytes(dados)
        finalizar(bruto, final, fmt["largura"], fmt["altura"], ext, qualidade)
        ok += 1
        custo = estimar_custo(uso, cfg["modelo"], precos)
        custo_total += custo or 0
        txt_custo = f", ~US$ {custo:.4f}" if custo is not None else ""
        print(f"    ✓ {final.relative_to(RAIZ)} ({time.time() - inicio:.1f}s{txt_custo})")
        if uso:
            print(f"      tokens: entrada {uso['entrada']}, imagem {uso['saida_imagem']}, "
                  f"texto {uso['saida_texto']}, pensamento {uso['pensamento']}")

        with open(manifesto, "a", encoding="utf-8") as m:
            m.write(json.dumps({
                "quando": datetime.now().isoformat(timespec="seconds"),
                "arquivo": str(final.relative_to(RAIZ)),
                "modelo": cfg["modelo"], "resolucao": cfg.get("resolucao"),
                "sku": sku, "cena": cena_nome, "formato": fmt_nome,
                "fotos_bone": [f.name for f in fotos], "prompt": prompt,
                "tokens": uso, "custo_estimado_usd": custo,
            }, ensure_ascii=False) + "\n")

    print(f"\nPronto: {ok} gerada(s), {pulados} já existiam, {falhas} falha(s).")
    if ok:
        print(f"Custo estimado desta rodada: ~US$ {custo_total:.4f}")
    print(f"Finais em: {saida_finais.relative_to(RAIZ)}/")
    return 0 if falhas == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
