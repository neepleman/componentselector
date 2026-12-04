# componentselector

Identifica componentes eletrônicos pelo microscópio USB e monta um inventário. Funciona **100% offline**
(OpenCV + Tesseract), sem consumir API.

> Captura → leitura da marcação → confirmação → inventário → **em qual espaço da caixa a peça vai**.

## Como funciona

1. Você coloca o componente sob o microscópio e aperta **ESPAÇO** na janela da câmera.
2. A imagem passa por limpeza (redução de ruído, contraste, binarização) e é lida pelo OCR em várias
   rotações (0°, 180°, 90° e 270°). A leitura para cedo se achar um casamento forte.
3. O texto lido é comparado com o **catálogo local** (~250 peças comuns) de forma tolerante a erros
   típicos de OCR (`O/0`, `I/1`, `S/5`, `B/8`, `Z/2`), letras faltando e sufixos como `PBF` ou `CT`.
4. Se a peça não está no catálogo, **regras de prefixo** dão um palpite (ex.: `IRL…` = MOSFET logic level,
   `78xx` = regulador, `74HC…` = lógica).
5. Você confirma no terminal (Enter), escolhe outro candidato ou digita o part number. Peças novas são
   cadastradas no **catálogo do usuário** e reconhecidas nas próximas leituras.
6. Cada leitura confirmada vai para um banco SQLite, junto com a foto.

MOSFETs mostram se são **logic level** (`★ LOGIC LEVEL`), parciais (`◐`, ex. 2N7000: liga com 5 V e fica
fraco com 3,3 V) ou não.

## Instalação

Requer Python 3.10 ou mais novo.

### 1. Tesseract (o motor de OCR)

- **Windows:** baixe o instalador em <https://github.com/UB-Mannheim/tesseract/wiki>. O programa procura
  em `C:\Program Files\Tesseract-OCR`. Se instalar em outro lugar, defina a variável de ambiente
  `TESSERACT_CMD` com o caminho do `tesseract.exe`.
- **Linux:** `sudo apt install tesseract-ocr`
- **macOS:** `brew install tesseract`

### 2. O programa

```bash
git clone https://github.com/neepleman/componentselector.git
```

```bash
cd componentselector
```

```bash
python -m venv .venv
```

Ative o ambiente (Windows: `.venv\Scripts\activate`; Linux/macOS: `source .venv/bin/activate`) e instale:

```bash
pip install -e .
```

**Recomendado:** o EasyOCR lê marcação gravada a laser muito melhor que o Tesseract. Ele instala o
PyTorch (algumas centenas de MB) e, na primeira execução, baixa uns 100 MB de modelos. Depois disso roda
offline. Quando está instalado, o programa passa a usá-lo automaticamente:

```bash
pip install -e ".[easyocr]"
```

## Uso: a janela (recomendado)

```bash
componentselector
```

Abre a interface gráfica com a câmera ao vivo, os candidatos, o espaço de destino em letras grandes e o
mapa dos 17 espaços. Escolha o número da câmera no canto superior direito (fica salvo).

| Tecla | Ação |
|---|---|
| Espaço | captura e lê a peça |
| Enter (ou duplo clique) | confirma o candidato selecionado |
| 1 a 6 | seleciona outro candidato |
| Esc | pula a peça |

Se nenhum candidato estiver certo, digite o part number no campo e confirme. Uma peça desconhecida abre
um formulário de cadastro, e ela passa a ser reconhecida nas próximas leituras.

- **Escanear peças novas**: cada peça confirmada entra no inventário e a janela mostra `→ N`, o espaço
  onde ela vai.
- **Reler: pilha / espaço N**: passe de novo as peças de um lugar; para cada uma a janela diz se fica ou
  para onde vai. Use **Terminar releitura** no fim.
- **Reorganizar caixa**: mostra a proposta de nova divisão e, se aceita, a lista do que fazer (com os
  botões "Reler agora" e "Já movi"). Ao fechar a janela depois de uma sessão, ela oferece isso sozinha.
- **Buscar**: procura no inventário (ex. só MOSFETs logic level) e mostra o espaço de cada peça.
- **Clique num espaço** do mapa para ver o que tem nele.
- **Etiquetas**: abre a página de etiquetas para imprimir.

## Uso no terminal

Os mesmos recursos existem como comandos. O modo de câmera no terminal precisa do OpenCV com janelas
(`pip install opencv-python`), que conflita com o que o EasyOCR instala; prefira a janela.

Descobrir qual índice é o microscópio:

```bash
componentselector cameras
```

Escanear (janela da câmera + confirmação no terminal):

```bash
componentselector escanear --camera 1
```

Na janela: **ESPAÇO/ENTER** captura e **Q/ESC** sai. O número de *nitidez* no canto ajuda a focar:
quanto maior, melhor.

No terminal, depois de cada leitura:

| Tecla | Ação |
|---|---|
| Enter | aceita o candidato [1] |
| `2`, `3`… | escolhe outro candidato |
| texto | digita o part number à mão |
| `r` | captura de novo |
| `p` | pula esta peça |
| `d` | desfaz o último registro |
| `s` | sai |

Depois ele pergunta a **quantidade**. Para um saquinho de peças iguais, leia uma e informe o total.

Procurar no inventário:

```bash
componentselector buscar --logic-level
```

```bash
componentselector buscar 7805
```

```bash
componentselector resumo
```

Testar o OCR em fotos salvas, sem gravar nada (útil para calibrar):

```bash
componentselector testar-ocr foto1.jpg foto2.jpg
```

### Opções úteis

- `--recorte 0.6`: usa só os 60% centrais da imagem (ignora o fundo e a bancada). O retângulo amarelo na
  janela mostra a área usada.
- `--rotacoes 0,180`: se você sempre coloca a peça "deitada" do mesmo jeito, testa menos rotações e fica
  mais rápido.
- `--ocr tesseract` / `--ocr easyocr`: força um motor de OCR (o padrão `auto` usa o EasyOCR se estiver
  instalado).
- `--largura 1920 --altura 1080`: pede uma resolução maior ao microscópio.
- `--dados PASTA` (ou a variável `COMPONENTSELECTOR_DADOS`): onde ficam o inventário, as fotos e o catálogo
  do usuário. O padrão é `~/componentselector_dados`.

## A caixa organizadora

A caixa tem 17 espaços: **1 a 5 grandes** (cerca de 100 TO-220) e **6 a 17 pequenos** (cerca de 50 TO-220).
O **17 é sempre "Diversos"**. A ocupação é medida em "TO-220 equivalentes", estimada pelo encapsulamento
(um TO-92 vale cerca de 0,25, um DIP-8 cerca de 0,6, um TO-3 cerca de 4).

- **Escaneando**, cada peça confirmada mostra `→ ESPAÇO N` no terminal e em letras grandes na janela da
  câmera. Uma categoria nova abre o próximo espaço livre (os grandes primeiro).
- **No fim da sessão**, o programa recalcula a melhor divisão: separa categorias grandes em
  subcategorias e dá espaço próprio a um part number numeroso (ex. muitos 7805), tentando mexer o
  mínimo no que já está guardado. Se você aceitar, ele diz o que fazer:
  - `Releia o espaço X`: rode `componentselector reler X` e passe as peças daquele espaço pelo
    microscópio; ele diz para onde cada uma vai (ou se fica).
  - `Mova TUDO do espaço X para o Y`: não precisa reler.
- As peças lidas **antes** de existir a caixa ficam na *pilha*. Para guardá-las:
  `componentselector reler pilha`.

```bash
componentselector caixa
```

Mostra os 17 espaços, a ocupação de cada um e as pendências.

```bash
componentselector reorganizar
```

Recalcula a divisão a qualquer momento.

```bash
componentselector etiquetas
```

Gera e abre uma página com as etiquetas dos espaços para imprimir.

## Dicas para leituras melhores

- **Luz oblíqua** (lanterna ou anel de LED inclinado) realça a marcação gravada a laser. Luz de cima
  costuma "apagar" o texto.
- Enquadre só a face com a marcação, com o texto o maior possível na tela.
- Peças "genéricas" às vezes trazem o prefixo da marca apagado ou ausente (ex. só `317T` em vez de
  `LM317T`). O programa reconhece mesmo assim, com confiança um pouco menor.
- Peças **SMD** (SOT-23 etc.) costumam ter só um código curto (ex. `A1`), não o part number. Nesse caso,
  digite o part number à mão; ele entra no catálogo do usuário.
- Se uma peça é lida errado com frequência, cadastre a leitura errada como *alias* em
  `catalogo_usuario.json`.

## Estrutura

```
componentselector/
  catalog.py        catálogo, regras de prefixo e casamento aproximado
  ocr.py            pré-processamento (OpenCV) e backends de OCR
  identify.py       foto → candidatos ranqueados
  camera.py         janela ao vivo do microscópio
  db.py             inventário SQLite
  cli.py            comandos
  data/catalog.json catálogo embutido (categorias, regras e peças)
tests/              testes (pytest), incluindo OCR em imagens sintéticas
```

Para rodar os testes:

```bash
pip install -e ".[dev]"
```

```bash
pytest
```
