# Catálogo IA: bonés

Gera **fotos de catálogo** e **vídeos curtos (Reels/anúncios)** de bonés com IA, mantendo o produto fiel às fotos reais. Usa a API do Gemini: Nano Banana para imagem e Omni Flash para vídeo. O trabalho é organizado em **campanhas**.

## Setup

1. Instale o Python 3.13 e o **ffmpeg** (precisa estar no PATH). O Microsoft Edge é usado para renderizar os SVGs da marca.
2. Crie o ambiente e instale as dependências:
   ```bash
   py -3.13 -m venv .venv
   .venv\Scripts\python -m pip install -U -r requirements.txt
   ```
3. Copie `.env.example` para `.env` e preencha `GEMINI_API_KEY`.
   **A conta precisa ter faturamento e crédito.** No nível gratuito, a cota de imagem e vídeo é zero (erro 429 `limit: 0`). Sem crédito pré-pago, a API devolve o erro 402 e não cobra nada.
4. Coloque a identidade visual em `marca/id-visual/`: `contravencao-lettering.svg` e `macaco-negativo.svg`. Ela fica fora do git.

Sempre rode os scripts pela venv: `.venv\Scripts\python ...`

## Estrutura

```
marca/                     comum a todas as campanhas
  id-visual/               lettering, mascote e manual da marca (fora do git)
  fonts/                   Cormorant Garamond (títulos) e Space Grotesk (textos)
modelos/roteiro.yaml       modelo de roteiro de vídeo
config.yaml                modelo de IA, resolução, formatos, prompt de catálogo e preços
campanhas/                 fora do git
  001-20261206/            NNN-AAAAMMDD
    entrada/bones/<sku>/   fotos do boné (1-..., 2-...) + descricao.txt curto, em inglês
    entrada/cenas/         fotos de pessoas para as imagens de catálogo
    roteiros/<nome>.yaml   roteiros de vídeo
    saida/catalogo/        imagens de catálogo
    saida/<roteiro>/       casting, keyframes, clipes e montagem de cada vídeo
```

Nos comandos, a campanha pode ser o nome completo (`001-20261206`) ou só o número (`001` ou `1`).

## Nova campanha: `campanha.py`

```bash
python campanha.py nova --roteiro dia-das-maes   # cria a 002-AAAAMMDD com o roteiro a partir do modelo
python campanha.py listar                        # campanhas, roteiros e bonés
```

## 1. Imagens de catálogo: `gerar.py`

Coloca o boné nas cenas da campanha, nos formatos feed (4:5), story (9:16) e loja (1:1).

```bash
python gerar.py 001 --dry-run                                   # mostra a fila, sem custo
python gerar.py 001 --sku ny-bege-destroyed --cena <nome> --formato feed --variacoes 1
python gerar.py 001 --refinalizar                               # refaz só o recorte, sem API
```

As saídas vão para `saida/catalogo/finais/<formato>/`. Cada imagem é registrada em `saida/catalogo/manifesto.jsonl`, com tokens e custo estimado.

## 2. Vídeo a partir de roteiro: `produzir.py` + `montar.py`

O roteiro tem estilo, personagem, cenas, tomadas aprovadas e pontos de corte. A regra é aprovar a imagem antes de pagar pelo vídeo:

```bash
python produzir.py 001 fora-da-lei casting --n 4         # retratos do personagem
python produzir.py 001 fora-da-lei escolher 5            # define o personagem oficial
python produzir.py 001 fora-da-lei keyframe --n 2        # 1º quadro de cada cena (imagem)
python produzir.py 001 fora-da-lei refazer c1-gancho:v1  # edita um keyframe trocando só o personagem
python produzir.py 001 fora-da-lei video --cena c1-gancho --n 2   # clipe a partir do keyframe aprovado
python montar.py 001 fora-da-lei [--sem-texto]           # montagem final, sem custo de API
```

O modelo de roteiro já vem com as configurações econômicas: casting em 1K, clipes de 4 s e a cena de produto só com movimento de câmera.

- **Arquivo usado:** nos keyframes e clipes, vale o marcado como `aprovado` em cada cena do YAML.
- **Montagem:** usa a seção `montagem` do YAML, com tomada, trechos `[início, fim, velocidade]`, correção de cor e textos.
- **Cena sem vídeo de IA:** uma cena com `animacao: camera` ganha uma aproximação suave sobre o keyframe aprovado (`camera: {duracao, zoom, foco}` no trecho). O custo é zero e o produto fica 100% fiel.
- **Onde fica a montagem:** em `saida/<roteiro>/montagem/`, com o `corte-bruto.mp4` e o `assinatura.jpg` (o quadro final em imagem). As peças separadas para finalizar com a trilha no CapCut ficam em `capcut/`.

## Campanhas

| Campanha | Conteúdo |
|---|---|
| `001-20261206` | Vídeo "Fora da lei" (18 s, 9:16, institucional, boné NY bege destroyed). Finalizado, só falta a trilha no CapCut. Inclui a assinatura alternativa "Quebrando regras." e 5 cenas de produto de outros bonés (`saida/fora-da-lei/variedade/`) |

**Modelos em uso:** `gemini-nano-banana-2.1` para imagem e `gemini-omni-flash-preview` para vídeo. O `gemini-omni-1.2-flash` dá 404 nesta chave.

## Custos medidos

| Item | Custo |
|---|---|
| Imagem 2K (Nano Banana 2.1) | ~US$ 0,055 (≈ R$ 0,36) |
| Clipe de 6 s em 720p (Omni Flash) | ~US$ 0,61. Cobra por segundo (~US$ 0,10/s) |
| Vídeo "Fora da lei" completo, com testes e retrabalho | **R$ 44** (valor real cobrado) |
| Próximo vídeo pelo modelo de roteiro (estimativa) | R$ 15 a 22 |

O câmbio efetivo medido foi ~R$ 6,60 por US$ 1, já com IOF. Os preços usados nas estimativas do terminal ficam em `config.yaml` → `precos`.

**Onde economizar:**
- Escolha o personagem antes dos keyframes.
- Gere 1 tomada por cena fácil e 2 só nas difíceis.
- Use clipes curtos.
- Nas cenas de produto, use o movimento de câmera em vez de vídeo de IA.

## Cuidados

- **Fidelidade do produto:** em movimento, prefira manter a frente do boné voltada para a câmera. Só peça ao modelo detalhes que aparecem nas fotos reais.
- **Textos e logo da marca** nunca são gerados pela IA: entram na montagem, a partir das fontes e dos SVGs.
- **Referência de pessoa real:** uma foto de pessoa real só é descrita em texto no roteiro, nunca enviada à IA, para não copiar o rosto.
- **Anúncio pago:** a Meta pode reprovar logos de terceiros (ex.: NY/MLB) sem licença.
- **Fotos de fornecedor** podem ter sido geradas ou editadas por IA. Confira cor do logo, detalhes e marca d'água antes de usar como referência.
