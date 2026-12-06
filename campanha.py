#!/usr/bin/env python3
"""
Cria e lista campanhas. Cada campanha é uma pasta campanhas/NNN-AAAAMMDD/:

  entrada/bones/<sku>/   fotos do boné (1-..., 2-...) + descricao.txt
  entrada/cenas/         fotos de pessoas para as imagens de catálogo (gerar.py)
  roteiros/<nome>.yaml   roteiros de vídeo (produzir.py e montar.py)
  saida/catalogo/        imagens de catálogo
  saida/<roteiro>/       casting, keyframes, clipes e montagem de cada vídeo

Uso:
  python campanha.py nova                          # próxima numeração, com a data de hoje
  python campanha.py nova --roteiro dia-das-maes   # já copia o modelo de roteiro
  python campanha.py listar
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date

import gerar as g

MODELO_ROTEIRO = g.RAIZ / "modelos" / "roteiro.yaml"


def campanhas() -> list:
    return sorted(p for p in g.CAMPANHAS.iterdir() if p.is_dir()) if g.CAMPANHAS.exists() else []


def cmd_nova(roteiro: str | None) -> int:
    numeros = [int(p.name.split("-")[0]) for p in campanhas() if p.name.split("-")[0].isdigit()]
    nome = f"{max(numeros, default=0) + 1:03d}-{date.today():%Y%m%d}"
    camp = g.CAMPANHAS / nome
    for sub in ("entrada/bones", "entrada/cenas", "roteiros", "saida"):
        (camp / sub).mkdir(parents=True, exist_ok=True)
    print(f"Campanha criada: {camp.relative_to(g.RAIZ)}")
    if roteiro:
        destino = camp / "roteiros" / f"{roteiro}.yaml"
        shutil.copy2(MODELO_ROTEIRO, destino)
        print(f"Roteiro: {destino.relative_to(g.RAIZ)} (preencha os <...>)")
    print("Próximo passo: coloque as fotos do boné em entrada/bones/<sku>/")
    return 0


def cmd_listar() -> int:
    lista = campanhas()
    if not lista:
        print("Nenhuma campanha. Crie com: python campanha.py nova")
    for camp in lista:
        roteiros = ", ".join(p.stem for p in sorted((camp / "roteiros").glob("*.yaml"))) or "-"
        bones = ", ".join(sorted(g.listar_bones(camp))) or "-"
        print(f"{camp.name}\n  roteiros: {roteiros}\n  bonés:    {bones}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Cria e lista campanhas.")
    sub = ap.add_subparsers(dest="acao", required=True)
    n = sub.add_parser("nova", help="cria a próxima campanha (NNN-AAAAMMDD)")
    n.add_argument("--roteiro", help="nome do roteiro a criar a partir do modelo (ex.: dia-das-maes)")
    sub.add_parser("listar", help="lista as campanhas, roteiros e bonés")
    args = ap.parse_args()
    if args.acao == "nova":
        return cmd_nova(args.roteiro)
    return cmd_listar()


if __name__ == "__main__":
    sys.exit(main())
