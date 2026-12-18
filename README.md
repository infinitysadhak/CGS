# CGS

Upload 5 or 6 documents. CGS builds and maintains a taxonomy, ontology, knowledge graph, semantic model and semantic layer from them. People answer only the questions it cannot settle.

## How a batch moves

1. **Mask.** Credentials are replaced with `[MASKED]` before text is stored. The original file is then deleted.
2. **Read tables and configs.** The extractor model maps each new layout once. After an L1 approver accepts the mapping, code reads every later file with that layout.
3. **Read documents.** The extractor proposes facts. Code checks that each quote, value and name is in the text. The verifier model checks doubtful ones.
4. **Find new concepts.** When two documents mention something outside the ontology, the reasoner model proposes a change. L1 and L2 must both approve.
5. **Publish.** Confident facts go live as a numbered release. The rest wait in Review.

## Try it on one machine

You need Python 3.12 or later and an empty PostgreSQL 16 database.

```
pip install -r requirements.txt pytest reportlab
export CGS_DSN=postgresql://USER:PASSWORD@127.0.0.1:5432/cgs CGS_AUTH=dev
export CGS_EXTRACTOR_URL=... CGS_VERIFIER_URL=... CGS_REASONER_URL=...   # each ends in /v1
uvicorn cgs.api:app --port 8900      # terminal 1, then open http://127.0.0.1:8900
python -m cgs.pipeline               # terminal 2
python tools/make_samples.py samples # made-up PCRF files
```

`CGS_AUTH=dev` lets anyone act as any user. Never use it with real data.
Without models, run `uvicorn tests.stub_models:app --port 8901` and point all three URLs at `http://127.0.0.1:8901/v1`. The stand-in only understands the sample files.

Run the tests with `python -m pytest`. Set `CGS_TEST_DSN` and `CGS_TEST_EVAL_DSN` to two separate empty databases; the second name must end in `_eval`. The tests drop every table in both.

## Put it on OpenShift

1. Load your taxonomy: `python tools/import_workbook.py Inventory.xlsx --sheet "Document Inventory" --levels Subdomain Component`. It is read only on first start.
2. Edit `config/ontology.yaml` and `config/metrics.yaml` with your own terms.
3. Edit every `CHANGE` in `deploy/openshift.yaml`.
4. Build and start:

```
oc new-project cgs
oc new-build --name cgs --binary --strategy docker
oc start-build cgs --from-dir . --follow
oc apply -f deploy/openshift.yaml
oc exec deploy/cgs -c worker -- python -m tools.check_models
```

Do not upload documents until the last command shows three `OK` lines.

## Let CGS draft the taxonomy and ontology

You do not need a finished taxonomy to begin. For every new batch:

1. Code collects possible names from the files: lists of values such as vendors and circles, abbreviations that are explained in the text, and names used often. Single devices, versions and addresses are left out.
2. The extractor model places them in the taxonomy, and suggests the classes, relations and attributes the tables need. The reasoner model checks longer ontology lists.
3. Code drops whatever does not fit, such as duplicates or links to classes that do not exist.
4. The batch waits. An L1 approver unticks what is wrong in the taxonomy list. The ontology list needs L1 and L2.
5. The batch is then read with the new knowledge.

What people untick is never suggested again. **Read now without waiting** reads the batch at once; approving the lists later reads it again. For documents uploaded earlier, press **Suggest taxonomy and ontology** on the batch. To skip this for one batch, untick the box on the upload form.

## Add to the taxonomy and ontology yourself

All of this is on the **Knowledge** page.

| To add | Where | Who decides |
|---|---|---|
| Circles, node types, vendors or other names | Add terms. One per line: `ePDG \| Evolved Packet Data Gateway` | An L1 approver adds directly. Others send it to Review |
| One class, relation, attribute or other name | Add to the ontology | L1 and L2, two different people |
| Many at once | The LLD starter set, or your own YAML file | L1 and L2 approve the whole list once |

Starter sets are the files in `config/packs`. Additions never change or remove what is already there.

Documents that were already uploaded are not read again by themselves. After the ontology has grown, an L1 approver can:

- press **Read again with the new ontology** on a batch. This covers its text and the tables that nobody has decided on.
- press **Read again** on a table layout. This also undoes an approval or a discard. Facts that came only from that layout are removed until it is approved again.

## When part of a file is too much for the model

Dense text and wide tables are read in smaller pieces automatically. If a small piece still fails, it is left out and the batch goes on. The file list on the Batches page then says which part could not be read for facts. Its text can still be found in Ask.

## Who approves

| `CGS_APPROVALS` | Meaning |
|---|---|
| `two-step` (default) | L1 and L2 approve as described on this page |
| `admin` | An admin alone approves everything. L1 and L2 approvers have no special rights |

`admin` is meant for building the first taxonomy and ontology. Nothing skips approval, and the audit log records which mode was used. Switch with `oc -n cgs set env deployment/cgs CGS_APPROVALS=admin`, and make sure at least one person is listed under `admin`.

## Tell CGS what something really is

Every question in Review has a comment box.

| Button | What it does | Who |
|---|---|---|
| Try again with this comment | CGS redoes that mapping, list or set of facts with your comment, then asks again | Approvers |
| Only save the comment | Colleagues can see it. A comment by an approver is also used as context | Anyone |
| Approve or reject | Your comment is saved with the decision | Approvers |

Comments are kept as notes on the **Knowledge** page, where an approver can add general notes or stop using one. A note is given to the models again whenever a name in it, or the item it was written on, appears in a document. Notes explain; a fact still needs a quote from a document. Passwords in comments are masked.

## Pictures, scans and diagrams

CGS reads pictures in Word, Excel and PDF files, scanned PDF pages, and PNG, JPEG or TIFF files. The text in them is read inside the worker (OCR); nothing is downloaded. Credentials that OCR recognises are blacked out in the stored picture too.

- Shapes and connectors drawn in Excel or Word are read exactly, without a model.
- For diagrams that are pictures, set a **Vision** model in Settings. It lists what is connected. Names that OCR did not find in the picture are dropped.
- Facts from pictures always go to Review, next to the picture.
- Files that were uploaded before this version were deleted after reading, so upload them again to have their pictures read.

## Search by meaning

Set an **Embedder** in Settings. Earlier documents are prepared in the background when no batch is running. Ask then combines keywords and meaning, and similar names are pointed out when CGS drafts the taxonomy. Without an embedder, search uses keywords only.

## Use a draft from Copilot or another assistant

On the **Knowledge** page, open **Import a draft**, copy the instructions, give them to the assistant with a few documents, and paste its YAML answer back. CGS checks each name against the documents it has read, unticks the names it cannot find, and opens the result in Review. Use only an assistant your organisation allows for these documents.

## Measure accuracy

Do this with your real models before relying on CGS, and again after any change to a model, a prompt or the ontology.

1. Put 5 or 6 documents in a folder. Copy `evaluation/pcrf_demo.yaml` and label them: every true fact, the plans that must not be published, and questions with the expected answers.
2. Create a database for it, once. On OpenShift: `oc exec deploy/cgs-db -- psql -c "CREATE DATABASE cgs_eval OWNER cgs"`
3. Run it with the same `CGS_*` variables as the app:

```
export CGS_EVAL_DSN=postgresql://USER:PASSWORD@HOST:5432/cgs_eval     # emptied on every run
python -m tools.evaluate evaluation/my_labels.yaml
python -m tools.evaluate evaluation/my_labels.yaml --compare data/evaluation/EARLIER.json
```

It uses the models saved in Settings and does not touch your real knowledge. Reports are saved in `data/evaluation` and quote your documents, so treat them as internal.

Facts are scored before anyone corrects them. Questions are scored after a simulated review based on your labels. Facts that are missing from your labels are listed, not scored.

## Files

| Path | Purpose |
|---|---|
| `cgs/parse.py`, `cgs/mask.py` | Read files, remove credentials |
| `cgs/pipeline.py` | Runs one batch |
| `cgs/facts.py` | The only code that changes facts |
| `cgs/review.py` | What each answer does |
| `cgs/semantic.py` | Metrics, graph, search and Ask |
| `tools/evaluate.py`, `evaluation/` | Accuracy report and labelled test sets |
| `cgs/pictures.py`, `cgs/vectors.py` | OCR and diagrams; search by meaning |
| `cgs/notes.py` | Comments and notes used as context |
| `cgs/learn.py` | Drafts taxonomy and ontology from the documents |
| `cgs/grow.py` | Additions by people, and reading again |
| `config/` | Starting taxonomy and ontology, metrics, approvers |

## Not built yet

- Pictures in EMF or WMF format (often pasted from Visio). Paste them as PNG.
- Virus scanning.
- Access rules per document. Everyone who signs in sees everything.
- Closing a fact that a newer document no longer mentions.
- OWL, SHACL and SPARQL export and rollback to an earlier release.
- Two tables that touch in one Excel sheet. Tables are separated by a blank row or column.
