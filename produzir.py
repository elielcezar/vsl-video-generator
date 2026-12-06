#!/usr/bin/env python3
"""
Produção de vídeo a partir de um roteiro: campanhas/<campanha>/roteiros/<nome>.yaml.
Tudo é salvo em campanhas/<campanha>/saida/<nome>/.

Etapas (cada uma só gasta depois que a anterior foi aprovada):
  1. casting    -> N retratos do personagem com o boné; você escolhe um
  2. keyframe   -> o primeiro quadro de cada cena (imagem)
  3. video      -> clipe a partir do keyframe aprovado (image-to-video)

Uso (a campanha pode ser o nome completo ou só o número):
  python produzir.py 001 fora-da-lei casting --n 4
  python produzir.py 001 fora-da-lei escolher 3        # opcao-3 vira o personagem oficial
  python produzir.py 001 fora-da-lei keyframe --n 2    # 2 versões de cada cena
  python produzir.py 001 fora-da-lei keyframe --cena c1-gancho --n 3
  python produzir.py 001 fora-da-lei video --cena c1-gancho --n 2
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import yaml

import gerar as g

RAIZ = Path(__file__).resolve().parent
# Definidos em main() a partir da campanha escolhida
CAMP: Path = RAIZ                    # campanhas/<campanha>
SAIDA: Path = RAIZ                   # campanhas/<campanha>/saida
CMD = "python produzir.py <campanha>"


def carregar_roteiro(nome: str) -> dict:
    caminho = CAMP / "roteiros" / f"{nome}.yaml"
    if not caminho.exists():
        existentes = ", ".join(p.stem for p in (CAMP / "roteiros").glob("*.yaml")) or "nenhum"
        raise SystemExit(f"Roteiro não encontrado: {caminho.relative_to(RAIZ)} (existentes: {existentes})")
    with open(caminho, encoding="utf-8") as f:
        return yaml.safe_load(f)


def montar(texto: str, rot: dict) -> str:
    return texto.replace("{personagem}", rot["personagem"].strip())


def ext_de(dados: bytes) -> str:
    return "png" if dados[:8] == b"\x89PNG\r\n\x1a\n" else "jpg"


def cliente():
    g.carregar_env()
    from google import genai
    return genai.Client(http_options={"retry_options": {"attempts": 1}})


def gerar_imagem(client, cfg, rot, nome, pasta: Path, prompt: str, refs: list[Path], aspect: str):
    partes = [g.preparar_imagem(p, cfg.get("max_lado_entrada", 2048)) for p in refs]
    inicio = time.time()
    dados, uso = g.gerar(client, cfg, prompt, partes, aspect)
    destino = pasta / f"{nome}.{ext_de(dados)}"
    destino.write_bytes(dados)
    custo = g.estimar_custo(uso, cfg["modelo"], cfg.get("precos", {}))
    with open(pasta / "manifesto.jsonl", "a", encoding="utf-8") as m:
        m.write(json.dumps({
            "quando": datetime.now().isoformat(timespec="seconds"), "arquivo": destino.name,
            "modelo": cfg["modelo"], "refs": [r.name for r in refs], "prompt": prompt,
            "tokens": uso, "custo_estimado_usd": custo,
        }, ensure_ascii=False) + "\n")
    return destino, time.time() - inicio, custo, uso


def cmd_casting(rot: dict, cfg: dict, nome_rot: str, n: int) -> int:
    fotos = g.imagens_em(g.pasta_bones(CAMP) / rot["bone"])
    if not fotos:
        print(f"Sem fotos em entrada/bones/{rot['bone']}/")
        return 1
    descricao = g.ler_txt(g.pasta_bones(CAMP) / rot["bone"] / "descricao.txt")
    prompt = (
        f"{rot['referencias_bone'].strip()}\n\n"
        f"Task: {montar(rot['casting']['prompt'], rot).strip()}\n\n"
        f"{rot['fidelidade'].strip()}\n\n"
        f"Product notes: {descricao}\n\n"
        f"Style: {rot['estilo'].strip()}"
    )
    pasta = SAIDA / nome_rot / "casting"
    pasta.mkdir(parents=True, exist_ok=True)
    existentes = len(list(pasta.glob("opcao-*")))
    nomes = [f"opcao-{existentes + i}" for i in range(1, n + 1)]
    # casting é só para escolher o rosto: resolução menor = ~35% mais barato
    cfg = {**cfg, "resolucao": rot["casting"].get("resolucao", cfg.get("resolucao", "2K"))}
    print(f"Casting: {n} retrato(s) | {cfg['modelo']} {cfg['resolucao']} | refs: {', '.join(f.name for f in fotos)}")

    client = cliente()
    total = 0.0
    falhas = 0
    with ThreadPoolExecutor(max_workers=min(n, 4)) as ex:
        futuros = {ex.submit(gerar_imagem, client, cfg, rot, nm, pasta, prompt, fotos,
                             rot["casting"]["aspect_ratio"]): nm for nm in nomes}
        for fut, nm in futuros.items():
            try:
                destino, dur, custo, uso = fut.result()
                total += custo or 0
                print(f"  ✓ {destino.relative_to(RAIZ)} ({dur:.0f}s, ~US$ {custo or 0:.4f}) tokens={uso}")
            except Exception as e:  # noqa: BLE001
                falhas += 1
                print(f"  ✗ {nm}: {e}")
    print(f"\nCusto estimado: ~US$ {total:.4f}. Escolha com: {CMD} {nome_rot} escolher <n>")
    return 0 if not falhas else 2


def personagem_oficial(nome_rot: str) -> Path | None:
    achados = list((SAIDA / nome_rot).glob("personagem.*"))
    return achados[0] if achados else None


def prompt_keyframe(rot: dict, cena: dict, n_fotos_bone: int, com_personagem: bool, descricao: str) -> str:
    refs = rot["referencias_bone"].strip()
    if com_personagem:
        refs += (f"\nPhoto {n_fotos_bone + 1} is the CHARACTER reference: the person in this "
                 "scene must be this exact same person: same face, hair, facial hair, tattoos "
                 "and build. Ignore that photo's background, pose and framing.")
    return (
        f"{refs}\n\n"
        f"Task: create the first frame of a vertical 9:16 video scene. "
        f"{montar(cena['keyframe'], rot).strip()}\n\n"
        f"{rot['fidelidade'].strip()}\n\n"
        f"Product notes: {descricao}\n\n"
        f"Style: Vertical 9:16. {rot['estilo'].strip()}"
    )


def cmd_keyframe(rot: dict, cfg: dict, nome_rot: str, filtro: list[str] | None, n: int) -> int:
    fotos = g.imagens_em(g.pasta_bones(CAMP) / rot["bone"])
    descricao = g.ler_txt(g.pasta_bones(CAMP) / rot["bone"] / "descricao.txt")
    retrato = personagem_oficial(nome_rot)
    cenas = {k: v for k, v in rot["cenas"].items() if not filtro or k in filtro}
    if not cenas:
        print(f"Nenhuma cena encontrada. Disponíveis: {', '.join(rot['cenas'])}")
        return 1
    if any(c.get("usa_personagem") for c in cenas.values()) and not retrato:
        print(f"Escolha o personagem antes: {CMD} {nome_rot} escolher <n>")
        return 1

    trabalhos = []
    for nome_cena, cena in cenas.items():
        com_p = bool(cena.get("usa_personagem"))
        refs = fotos + ([retrato] if com_p else [])
        prompt = prompt_keyframe(rot, cena, len(fotos), com_p, descricao)
        pasta = SAIDA / nome_rot / "keyframes" / nome_cena
        pasta.mkdir(parents=True, exist_ok=True)
        existentes = len(list(pasta.glob("v*.*")))
        for i in range(1, n + 1):
            trabalhos.append((f"v{existentes + i}", pasta, prompt, refs))

    print(f"Keyframes: {len(trabalhos)} imagem(ns) | {cfg['modelo']} | cenas: {', '.join(cenas)}")
    client = cliente()
    total, falhas = 0.0, 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        futuros = [(ex.submit(gerar_imagem, client, cfg, rot, nm, pasta, prompt, refs, "9:16"), pasta.name, nm)
                   for nm, pasta, prompt, refs in trabalhos]
        for fut, cena_nome, nm in futuros:
            try:
                destino, dur, custo, _ = fut.result()
                total += custo or 0
                print(f"  ✓ {destino.relative_to(RAIZ)} ({dur:.0f}s, ~US$ {custo or 0:.4f})")
            except Exception as e:  # noqa: BLE001
                falhas += 1
                print(f"  ✗ {cena_nome}/{nm}: {e}")
    print(f"\nCusto estimado: ~US$ {total:.4f}")
    return 0 if not falhas else 2


def cmd_refazer(rot: dict, cfg: dict, nome_rot: str, alvos: list[str], n: int) -> int:
    """Edita keyframes aprovados trocando só o personagem pelo retrato oficial atual."""
    fotos = g.imagens_em(g.pasta_bones(CAMP) / rot["bone"])
    retrato = personagem_oficial(nome_rot)
    if not retrato:
        print(f"Escolha o personagem antes: {CMD} {nome_rot} escolher <n>")
        return 1
    trabalhos = []
    for alvo in alvos:
        cena, _, versao = alvo.partition(":")
        pasta = SAIDA / nome_rot / "keyframes" / cena
        base = next(iter(pasta.glob(f"{versao}.*")), None)
        if not base:
            print(f"Não achei {cena}/{versao}")
            return 1
        prompt = (
            "IMAGE 1 is an APPROVED video frame. Keep it exactly: same composition, framing, "
            "camera angle, pose, hands, clothing, background, lighting, colors and the cap "
            "(position, shape, logo and details).\n"
            f"The next {len(fotos)} image(s) are reference photos of the real cap, only to keep "
            "it faithful.\n"
            f"The LAST image is the CHARACTER reference. Change ONLY the person in IMAGE 1 so "
            "they are this exact same person: same face, hair, facial hair, tattoos and build. "
            "Ignore that photo's background, pose and framing.\n\n"
            f"Character: {rot['personagem'].strip()}\n\n"
            f"Style: Vertical 9:16. {rot['estilo'].strip()}"
        )
        existentes = len(list(pasta.glob("v*.*")))
        for i in range(1, n + 1):
            trabalhos.append((f"v{existentes + i}", pasta, prompt, [base, *fotos, retrato], alvo))

    print(f"Refazer: {len(trabalhos)} imagem(ns) | {cfg['modelo']} | base: {', '.join(alvos)}")
    client = cliente()
    total, falhas = 0.0, 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        futuros = [(ex.submit(gerar_imagem, client, cfg, rot, nm, pasta, prompt, refs, "9:16"), alvo, nm)
                   for nm, pasta, prompt, refs, alvo in trabalhos]
        for fut, alvo, nm in futuros:
            try:
                destino, dur, custo, _ = fut.result()
                total += custo or 0
                print(f"  ✓ {destino.relative_to(RAIZ)} (de {alvo}, {dur:.0f}s, ~US$ {custo or 0:.4f})")
            except Exception as e:  # noqa: BLE001
                falhas += 1
                print(f"  ✗ {alvo} -> {nm}: {e}")
    print(f"\nCusto estimado: ~US$ {total:.4f}")
    return 0 if not falhas else 2


def _baixar_video(interacao) -> bytes:
    """Bytes do vídeo: inline (base64) ou por URI autenticada com a chave."""
    import base64
    import os
    out = getattr(interacao, "output_video", None)
    if out is not None and getattr(out, "data", None):
        return base64.b64decode(out.data)
    uri = getattr(out, "uri", None) if out is not None else None
    if not uri:
        for step in reversed(getattr(interacao, "steps", None) or []):
            for bloco in (getattr(step, "content", None) or []):
                if getattr(bloco, "type", None) == "video":
                    if getattr(bloco, "data", None):
                        return base64.b64decode(bloco.data)
                    uri = getattr(bloco, "uri", None) or uri
    if not uri:
        raise g.SemImagem("A resposta não trouxe vídeo: " + str(interacao)[:600])
    import httpx
    r = httpx.get(uri, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                  follow_redirects=True, timeout=300)
    r.raise_for_status()
    return r.content


def _tokens_video(interacao) -> dict:
    uso = getattr(interacao, "usage", None)
    if uso is None:
        return {}
    d = uso.model_dump(exclude_none=True)
    por_mod = {str(m.get("modality", "")).lower(): m.get("tokens", 0)
               for m in d.get("output_tokens_by_modality", [])}
    return {"entrada": d.get("total_input_tokens", 0), "saida_video": por_mod.get("video", 0),
            "saida_total": d.get("total_output_tokens", 0), "pensamento": d.get("total_thought_tokens", 0)}


def cmd_video(rot: dict, cfg: dict, nome_rot: str, cenas_sel: list[str], n: int) -> int:
    modelo = cfg.get("_video_modelo") or rot.get("video_modelo", "gemini-omni-1.2-flash")
    fotos = g.imagens_em(g.pasta_bones(CAMP) / rot["bone"])
    descricao = g.ler_txt(g.pasta_bones(CAMP) / rot["bone"] / "descricao.txt")
    client = cliente()
    pendentes = []
    for nome_cena in cenas_sel:
        cena = rot["cenas"][nome_cena]
        if cena.get("animacao") == "camera":
            print(f"  – {nome_cena}: animacao 'camera' (feita no montar.py, sem custo). Pulando.")
            continue
        kf_pasta = SAIDA / nome_rot / "keyframes" / nome_cena
        keyframe = next(iter(kf_pasta.glob(f"{cena['aprovado']}.*")), None)
        if not keyframe:
            print(f"Keyframe aprovado não encontrado: {nome_cena}/{cena.get('aprovado')}")
            return 1
        prompt = (
            "IMAGE 1 is the FIRST FRAME of the video: start exactly from it and keep the same "
            "person, place, lighting and framing. IMAGE 2 is a reference photo of the real cap "
            "(the product): the cap must keep exactly this shape, colors, logo and details in "
            f"every frame. Never morph, redraw or blur the logo. Product notes: {descricao}\n\n"
            f"Motion: {montar(cena['video'], rot).strip()}\n\n"
            f"Style: Vertical 9:16. {rot['estilo'].strip()} No music, no voice."
        )
        partes = [g.preparar_imagem(keyframe, 2048), g.preparar_imagem(fotos[0], 2048)]
        pasta = SAIDA / nome_rot / "clipes" / nome_cena
        pasta.mkdir(parents=True, exist_ok=True)
        existentes = len(list(pasta.glob("v*.mp4")))
        for i in range(1, n + 1):
            nm = f"v{existentes + i}"
            dur = str(cena.get("video_duracao") or rot.get("video_duracao", "6s"))
            fmt = {"type": "video", "aspect_ratio": "9:16", "delivery": "inline",
                   "resolution": rot.get("video_resolucao", "720p"), "duration": dur}
            try:
                inter = client.interactions.create(
                    model=modelo, input=[{"type": "text", "text": prompt}, *partes],
                    response_format=fmt, background=True, timeout=120)
            except Exception as e:  # noqa: BLE001
                reserva = str(rot.get("video_duracao_reserva", "6s"))
                if dur == reserva or getattr(e, "status_code", None) not in (400, 422):
                    print(f"  ✗ {nome_cena}/{nm}: {e}")
                    return 2
                # duração recusada pelo modelo: tenta a de reserva (recusa não é cobrada)
                print(f"  ! {nome_cena}/{nm}: duração {dur} recusada ({str(e)[:160]}). Usando {reserva}.")
                fmt["duration"] = reserva
                inter = client.interactions.create(
                    model=modelo, input=[{"type": "text", "text": prompt}, *partes],
                    response_format=fmt, background=True, timeout=120)
            print(f"  … {nome_cena}/{nm} enviado (id {inter.id}, status {inter.status})")
            pendentes.append((nome_cena, nm, pasta, inter.id, time.time(), keyframe.name, prompt))

    falhas = 0
    for nome_cena, nm, pasta, iid, t0, kf, prompt in pendentes:
        while True:
            inter = client.interactions.get(iid, timeout=60)
            if inter.status not in ("in_progress", "queued"):
                break
            if time.time() - t0 > 20 * 60:
                print(f"  ✗ {nome_cena}/{nm}: passou de 20 min, ainda {inter.status} (id {iid})")
                break
            time.sleep(10)
        if inter.status != "completed":
            falhas += 1
            print(f"  ✗ {nome_cena}/{nm}: status {inter.status}. {str(inter)[:500]}")
            continue
        try:
            dados = _baixar_video(inter)
        except Exception as e:  # noqa: BLE001
            falhas += 1
            print(f"  ✗ {nome_cena}/{nm}: {e}")
            continue
        destino = pasta / f"{nm}.mp4"
        destino.write_bytes(dados)
        tok = _tokens_video(inter)
        p = cfg.get("precos", {}).get(modelo, {})
        custo = None
        if p and tok:
            custo = round((tok["entrada"] * p.get("entrada", 0)
                           + tok["saida_video"] * p.get("saida_video", 0)
                           + (tok["saida_total"] - tok["saida_video"] + tok["pensamento"]) * p.get("saida_texto", 0))
                          / 1_000_000, 4)
        with open(pasta / "manifesto.jsonl", "a", encoding="utf-8") as m:
            m.write(json.dumps({"quando": datetime.now().isoformat(timespec="seconds"),
                                "arquivo": destino.name, "modelo": modelo, "keyframe": kf,
                                "id": iid, "prompt": prompt, "tokens": tok,
                                "custo_estimado_usd": custo}, ensure_ascii=False) + "\n")
        print(f"  ✓ {destino.relative_to(RAIZ)} ({time.time() - t0:.0f}s, {len(dados)/1e6:.1f} MB, "
              f"~US$ {custo if custo is not None else '?'}) tokens={tok}")
    return 0 if not falhas else 2


def cmd_escolher(nome_rot: str, n: int) -> int:
    pasta = SAIDA / nome_rot / "casting"
    achados = list(pasta.glob(f"opcao-{n}.*"))
    if not achados:
        print(f"Não achei opcao-{n} em {pasta.relative_to(RAIZ)}")
        return 1
    destino = SAIDA / nome_rot / f"personagem{achados[0].suffix}"
    for antigo in (SAIDA / nome_rot).glob("personagem.*"):
        antigo.unlink()
    shutil.copy2(achados[0], destino)
    print(f"Personagem oficial: {destino.relative_to(RAIZ)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Produz vídeo a partir de um roteiro.")
    ap.add_argument("campanha", help="pasta em campanhas/ (ex.: 001 ou 001-20261206)")
    ap.add_argument("roteiro", help="nome do arquivo em <campanha>/roteiros/ (sem .yaml)")
    sub = ap.add_subparsers(dest="etapa", required=True)
    c = sub.add_parser("casting", help="gera retratos do personagem")
    c.add_argument("--n", type=int, default=4)
    c.add_argument("--modelo", help="sobrescreve o modelo do config")
    e = sub.add_parser("escolher", help="define o retrato oficial")
    e.add_argument("n", type=int)
    k = sub.add_parser("keyframe", help="gera o primeiro quadro de cada cena")
    k.add_argument("--cena", nargs="*", help="só estas cenas (ex.: c1-gancho c3-detalhe)")
    k.add_argument("--n", type=int, default=2, help="versões por cena")
    k.add_argument("--modelo", help="sobrescreve o modelo do config")
    r = sub.add_parser("refazer", help="troca só o personagem em keyframes aprovados")
    r.add_argument("alvos", nargs="+", help="cena:versão, ex.: c1-gancho:v1 c4-olhar:v2")
    r.add_argument("--n", type=int, default=2)
    r.add_argument("--modelo", help="sobrescreve o modelo do config")
    v = sub.add_parser("video", help="gera clipes a partir dos keyframes aprovados")
    v.add_argument("--cena", nargs="+", required=True, help="ex.: c3-detalhe")
    v.add_argument("--n", type=int, default=1, help="versões por cena")
    v.add_argument("--modelo", help="modelo de vídeo (padrão: video_modelo do roteiro)")
    args = ap.parse_args()

    global CAMP, SAIDA, CMD
    CAMP = g.achar_campanha(args.campanha)
    SAIDA = CAMP / "saida"
    CMD = f"python produzir.py {CAMP.name.split('-')[0]}"
    rot = carregar_roteiro(args.roteiro)
    cfg = g.carregar_config()
    if args.etapa == "video":
        if args.modelo:
            cfg["_video_modelo"] = args.modelo
        return cmd_video(rot, cfg, args.roteiro, args.cena, args.n)
    if getattr(args, "modelo", None):
        cfg["modelo"] = args.modelo

    if args.etapa == "casting":
        return cmd_casting(rot, cfg, args.roteiro, args.n)
    if args.etapa == "escolher":
        return cmd_escolher(args.roteiro, args.n)
    if args.etapa == "keyframe":
        return cmd_keyframe(rot, cfg, args.roteiro, args.cena, args.n)
    if args.etapa == "refazer":
        return cmd_refazer(rot, cfg, args.roteiro, args.alvos, args.n)
    return 1


if __name__ == "__main__":
    sys.exit(main())
