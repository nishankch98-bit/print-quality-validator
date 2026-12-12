# Print Quality Validator

**Check a print design for common print defects with a local AI decision model.** Drop in a screenshot from an online design editor and get a Flag/Pass verdict, a probability and the time taken for each of 8 print-readiness checks. It runs entirely on your own machine, using the open-weight [Clef-Flash 9B](https://huggingface.co/Cloudflare/clef-flash) model through [Ollama](https://ollama.com).

> **Status: proof of concept.** It works end to end and is useful for experimenting, but it has only been tested on a handful of images. See [Results so far](#results-so-far) and [Limitations](#limitations) before relying on it.

![Validation results for a card with white strips at its edges](docs/screenshots/03_results_list.png)

## Why

When people upload their own artwork to be printed, the same mistakes keep coming up: the background doesn't reach the edge, so a white sliver shows after cutting; a logo is low resolution; text sits too close to the cut line. Rule-based preflight tools catch some of this from the print file, but judging *intent* (is that border deliberate or an accident?) needs something that looks at the design the way a person would.

This project tests whether a **decision model** can make those calls from a screenshot. A decision model doesn't write text. It scores a fixed set of answers to each question and returns probabilities. That makes it a good fit for yes/no quality gates. The [product brief](docs/PRODUCT_BRIEF.md) has the full reasoning.

## The 8 checks

| # | Check | What it looks for |
|---|---|---|
| 1 | Unintended white lines | White lines or strips along the outer edges of the design |
| 2 | Intentional vs unintentional border | No border, a deliberate border, or an accidental one. Only *accidental* is flagged |
| 3 | Visible blur | Text, logos or photos that look soft or out of focus |
| 4 | Visible pixelation | Images or logos that look blocky because their resolution is too low |
| 5 | Meaningful content outside safety area | Text, logos, images or QR codes outside the dashed safety line |
| 6 | Insufficient bleed | Background or edge artwork that doesn't reach the bleed edge |
| 7 | Text outside safety area | Any text outside, or crossing, the safety line |
| 8 | Text readability risk | Text likely to be hard to read in print: small, thin, low contrast or on a busy background |

The wording of every check lives in [`checks.json`](checks.json) and can be edited in the app's **Prompts** tab.

## Features

- **Single upload:** Flag/Pass per check with the model's probability, a plain-English sentence explaining each verdict, and the exact question the model was asked.
- **Timing:** model inference, pre-processing, server total and browser round trip for every screenshot.
- **Threshold sliders:** drag the threshold on any check and every result re-scores instantly, without running the model again.
- **Batch + Excel:** upload many screenshots with an Excel manifest of expected answers. You get accuracy, precision and recall per check, suggested thresholds, and a results workbook.
- **Prompt editor:** edit the questions, test a draft against the saved version side by side, and keep a version history.
- **Private by default:** everything runs locally, and no image leaves your machine.

## Requirements

| | |
|---|---|
| Computer | Mac with Apple silicon (M1 or later) and **16 GB of memory or more**. Tested on an M3 Pro with 18 GB, where it works but the Mac uses swap while the model is loaded. Linux and Windows should work in principle (Ollama and Python run there) but are untested |
| Disk | About 13 GB free (the model is 12.4 GB) |
| Software | Python 3.10+ and Ollama 0.35.1+ |

## Quick start

```bash
# 1. Install Ollama from https://ollama.com/download and open it once, then download the model (about 12 GB)
ollama pull clef-flash:9b

# 2. Get the code
git clone https://github.com/<your-username>/print-quality-validator.git
cd print-quality-validator

# 3. Start it (the first run creates a Python virtual environment, about 1 minute)
./run.sh
```

Open **<http://localhost:8000>**.

- `run.sh` starts Ollama if it isn't already running.
- The model loads into memory on the first check and **unloads after 2 minutes** without checks. **Stop model now** in the status line frees the memory straight away.
- Stop the app with **Ctrl+C**. If Ollama keeps running, quit the Ollama app or run `pkill -f "ollama serve"`.

**Try the interface without the model:** `CLEF_BACKEND=mock ./run.sh`. This mode returns random sample values, clearly marked as mock, so never use it to judge accuracy.

## How to use it

### 1. Check a screenshot

Drop a PNG, JPEG or WebP screenshot, optionally add the product type and print size, and click **Run validations**. Once the model is loaded, each screenshot takes about **18 s** on an M3 Pro.

**For best results:** keep the editor's **safety-area and bleed guides visible**, capture the whole printable area, and use the same zoom level each time. The model judges safety and bleed from those guide lines.

![Result card with the time taken](docs/screenshots/02_result_card.png)

*The first check after starting also loads the model from disk, which is why this one took 99.6 s. That load time varies with free memory. Later checks take about 18 s.*

### 2. Read the result

- **The %** is the model's estimate that the problem **is present**. 0% means it's sure the design is fine, 100% means it's sure there's a problem. It is *not* how confident the model is in the verdict.
- **Flag / Pass:** a check is flagged when its % is at or above the check's **threshold**, the white marker on the bar. Each row says this in a sentence.
- **Why was it flagged?** The model only returns probabilities, so it can't say *where* the problem is. **What does this check look for?** shows the plain description and the exact question that was sent.

![A check opened to show the exact question sent to the model](docs/screenshots/04_check_explained.png)

### 3. Try a different threshold

Drag the white marker on any bar. The verdict, the summary line and any batch statistics update immediately. Unsaved changes appear in a bar at the top, with **Reset** and **Save as defaults**.

![Unsaved threshold change](docs/screenshots/05a_threshold_bar.png)
![Lowering the bleed threshold to 37% flags a 43% score](docs/screenshots/05b_threshold_row.png)

### 4. Run a labelled batch

1. In **Batch + Excel**, click **Download manifest template**.
2. Add one row per screenshot: `filename`, optional `product_type`, `print_size` and `notes`, then for each check an `expected_<check>` cell with **Flag** (the problem is there), **Pass**, or blank if it isn't labelled.
3. Drop the screenshots (or choose a folder), attach the manifest, and click **Run batch**.

![Batch summary with accuracy per check](docs/screenshots/07_batch_summary.png)

**Suggest thresholds from labels** proposes a threshold per check. If no threshold would improve accuracy, it keeps the current one and says so, and it warns when there are too few labelled images. **Download results (.xlsx)** gives four sheets: a summary, one row per image with mismatches highlighted, a threshold sweep from 5% to 95%, and the model, prompts and thresholds used.

For large datasets, the command line does the same:

```bash
.venv/bin/python batch.py --images my_dataset/ --manifest my_dataset/manifest.xlsx --out results.xlsx
```

### 5. Improve the prompts

The **Prompts** tab lets you edit the shared context sent with every screenshot, plus each check's label, description, question and "is / isn't a problem" wording. **Test the draft against the saved prompts** runs the same images with both versions side by side. **Save as new version** keeps the old one in `checks_history/`. All 8 questions are scored together in one request, so editing one can shift the others slightly; always compare the whole set.

![Prompt editor](docs/screenshots/10_prompts_editor.png)

## How it works

```
screenshot ──► resize if > 2,048 px ──► one request to Ollama /v1/systemone
                                          state:     how to read an editor screenshot (+ product, size)
                                          images:    the screenshot
                                          questions: 8 typed questions (7 yes/no, 1 three-way choice)
            ◄── probability per answer ◄── Clef-Flash scores every option of every question in one pass
probability ≥ threshold ──► Flag, otherwise Pass
```

The request follows the [System One / Jev decision API](https://docs.ollama.com/capabilities/decision) that Ollama exposes for decision models. The app itself is a small FastAPI server with a single HTML page and no build step.

## Results so far

Run on the 7 synthetic images in [`samples/`](samples): a fictional business card, plus 6 copies with one defect each (white edges, blur, pixelation, text outside the safety line, low-contrast text, a deliberate border). They're generated by [`samples/make_samples.py`](samples/make_samples.py), and the expected answers follow from how each image was built. Live model, default 50% thresholds.

| Check | Result | Evidence |
|---|---|---|
| Unintended white lines | ✅ 7/7 correct | 67% on the white-edges card vs 12–40% on the others |
| Intentional vs unintentional border | ✅ 7/7 | 57% "accidental" on the white-edges card; the deliberate frame was correctly *not* flagged (30%) |
| Visible blur | ✅ 6/6 labelled | 86% on the blurred card vs 10–12% on sharp ones |
| Visible pixelation | ✅ 7/7 | 88% on the pixelated card vs 26–43% |
| Text outside safety area | ✅ 7/7 | 65% vs 30–36% |
| Insufficient bleed | ⚠️ 6/7: ranked right, but scores low | 43% on the problem card vs 23–33%. A threshold of about 39% would separate them |
| Text readability risk | ⚠️ 4/7 | Blurred and pixelated text scored highest (42–46%), but the low-contrast tagline was missed (31%, the same as the clean card) |
| Meaningful content outside safety area | ❌ 2/7: no signal | Every image scored 49–55% |
| **Overall** | **83.6%** of 55 labelled answers | Median 18.1 s per image, 95th percentile 18.6 s; 7 images in 128 s |

**Read these numbers with care.** The defects are deliberately obvious, and the same person made the images and the labels. An earlier, unpublished run on a few real editor screenshots showed the same pattern for blur, pixelation and white edges, but "text outside safety area" was weaker there. A labelled set of 50+ real designs is the next step; see the [product brief](docs/PRODUCT_BRIEF.md).

## Limitations

- **Probabilities aren't calibrated.** The 50% default is a starting point; tune thresholds on labelled data.
- **It sees a screenshot, not the print file.** Zoom level affects blur and pixelation. Images over 2,048 px on the long edge are shrunk, which can hide pixelation (change this with `PQV_MAX_EDGE`).
- **It depends on the editor's guide lines** for safety and bleed. If they're hidden, or drawn very differently, those checks are less reliable.
- **No "where":** it says *whether* there's a problem, not where.
- **Laptop speed:** about 18 s per image on an M3 Pro. The model's published latency (about 39 ms median) is for data-centre GPUs and short text inputs, so it isn't comparable.
- English prompts only. Nothing is fine-tuned for print.

## Troubleshooting

| Problem | Fix |
|---|---|
| Red banner "Clef-Flash is not available" | Ollama isn't running (open the app, or run `./run.sh` again), or the model isn't downloaded (`ollama pull clef-flash:9b`) |
| First check is slow | The model is loading from disk, which takes 20 s to over a minute depending on free memory. Later checks take about 18 s |
| Mac slows down | Close other heavy apps, or click **Stop model now** between sessions |
| `python3: command not found` | Install Python 3.10+ from [python.org](https://www.python.org/downloads/) |
| Port 8000 already in use | `PORT=8010 ./run.sh`, then open <http://localhost:8010> |
| `./run.sh: Permission denied` | Run `chmod +x run.sh` once, or start it with `bash run.sh` |

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `CLEF_BACKEND` | `ollama` | `mock` to try the interface without the model |
| `CLEF_MODEL` | `clef-flash:9b` | Model tag |
| `OLLAMA_HOST` | `http://localhost:11434` | Where Ollama runs |
| `OLLAMA_BIN` | `ollama` on your PATH | Path to the Ollama binary, if `run.sh` can't find it |
| `CLEF_KEEP_ALIVE` | `2m` | How long the model stays in memory after the last check |
| `PQV_MAX_EDGE` | `2048` | Longest image edge sent to the model, in px |
| `PQV_CHECKS` | `checks.json` | Use a different checks file |
| `PORT` | `8000` | Web page port |

## Project layout

```
run.sh               start script
app.py               FastAPI server
batch.py             command-line batch runner
checks.json          the 8 questions, descriptions and thresholds
pqv/core.py          image prep, request building, scoring, timing, prompt versions
pqv/backends.py      Ollama client and mock backend
pqv/excel.py         manifest template, scoring against labels, results workbook
static/index.html    the whole UI (no build step)
samples/             synthetic test images, their manifest, and the script that makes them
docs/                product brief and screenshots
```

## Credits and licence

- Model: [Clef-Flash](https://huggingface.co/Cloudflare/clef-flash) by Cloudflare (Apache 2.0), served with [Ollama](https://ollama.com). The model weights are downloaded by Ollama and aren't part of this repository.
- This project is released under the [MIT licence](LICENSE).
