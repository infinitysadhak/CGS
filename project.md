# CGS project summary

Last updated: 16 December 2026

## Status

- **Built:** a working first version of the app, from upload to answers, with LLM endpoints set in the portal.
- **Added after an outside review:** accuracy test set, split-screen review, better name matching, several tables per Excel sheet.
- **Tested:** with made-up PCRF files, a real PostgreSQL database and stand-in models.
- **Not tested:** with the real Qwen, Llama and Scout models, or on an OpenShift cluster.
- **Do not deploy yet:** `deploy/openshift.yaml` does not match the current app. See [OpenShift deployment](#openshift-deployment-waiting-for-approval).

## Goal

A web app where a user uploads documents and the system builds and maintains:

| Output | Meaning | Example |
|---|---|---|
| Taxonomy | Agreed terms, their hierarchy and other names | "MUM" is another name for Mumbai |
| Ontology | Types of things, how they relate, and the rules | A network function is located in a circle |
| Knowledge graph | The actual facts, each with a source | PCRF-MUM-01 has 2,000,000 licensed sessions |
| Semantic model (metrics) | Business numbers with one approved formula | Utilisation = used ÷ licensed |
| Semantic layer | One way to ask questions across all of these | "What is PCRF utilisation in Mumbai?" |

## Requirements

1. Accept Excel, Word, PDF, JSON, other config files and text through a web page.
2. Process batches of 5–6 documents in a few hours, one day at most. Bulk processing of the full library of about 7,800 documents is not needed.
3. Run entirely inside the OpenShift cluster. Organisation data must not leave the organisation.
4. Use the LLMs already running on the cluster, on CPU.
5. Run the app itself on OpenShift.
6. Let LLM endpoints be configured from the UI.
7. Agent-style working was requested. It is planned for after the fixed pipeline is proven.

## Environment

| Item | Detail |
|---|---|
| Cluster | 7-node OpenShift |
| Nodes 1–3 | Gen10 servers, Intel Gen2 CPUs. Not suitable for LLMs |
| Nodes 4–7 | Intel Gen4 CPUs, 350 GB RAM each, reserved for LLMs |
| Gen4 CPU | Given as 20 cores, 80 threads. Assumed to be 2 sockets × 20 cores × 2 threads, so 40 physical cores per node. Confirm with `lscpu` |
| Internet | Available to the cluster through a proxy |
| Sandbox | An extra VM with whitelisted internet can be provided if needed |

### Models already running

| Model | Max model length | Role in CGS |
|---|---|---|
| Qwen3-30B-A3B | 16,384 | **Extractor:** reads documents and answers questions |
| Llama 3.1 8B Instruct | 4,096 | **Verifier:** checks doubtful facts |
| Llama 4 Scout 17B-16E Instruct | 131,072 | **Reasoner:** proposes ontology changes, about one call per batch |
| Fourth Gen4 node | Free | More Qwen replicas if speed requires it |

## Decisions

| Decision | Reason |
|---|---|
| Models propose, code and people decide | Prevents invented facts from being published |
| PostgreSQL holds the truth | Other stores can be rebuilt from it |
| Configs and tables: the model maps each layout once, then code reads them | Faster and more reliable on CPU |
| Every fact keeps its source quote | Answers can be checked |
| Start with a small ontology and grow it batch by batch | Avoids duplicate and inconsistent classes |
| A new concept is proposed after 2 documents mention it, or when a user asks for it | Keeps the ontology small |
| Ontology changes need L1 and L2, from different people | Protects the shared structure |
| Confident facts publish at once; doubtful ones wait in Review | One slow reviewer does not hold up a batch |
| Vendor, circle and feature are links, not classes | No classes such as "OracleMumbaiPCRF" |
| Facts that change, such as capacity, carry dates | Old values are kept as history |
| The code calculates metrics, not the LLM | Numbers cannot be made up |
| Credentials are masked before storage, then originals are deleted | IP addresses and FQDNs are kept |

### Ideas that were replaced

| Earlier idea | Now |
|---|---|
| Process the whole library over several days | Batches of 5–6 documents |
| Learn the ontology from 150 sample documents | Grow it batch by batch |
| Temporal, then Argo Workflows | One Python worker with a job table |
| Fuseki, Cube and pgvector from the start | PostgreSQL only. Add the others when needed |
| Download VM and firewall plan | Set aside at the user's request, because the models are already running |

### Options for later

- **Gemma 4 26B-A4B** as the verifier in place of Llama 3.1 8B. It should be lighter per token and can read images. Compare both on facts labelled by SMEs first.
- **NVIDIA Auto-Ontology** for the semantic model over database tables. It does not list documents as an input, and by default it calls models hosted by NVIDIA. Use it only with internal endpoints, on made-up data first.
- **Agents**, limited to unclear work: ontology curator, gap finder, conflict investigator and Q&A.
- **Argo Workflows, Fuseki, Cube** when volume, SPARQL or dashboards need them.

## How the taxonomy and ontology grow

CGS drafts both from the documents, so no finished taxonomy is needed to begin. Each new batch first produces two lists: names for the taxonomy (L1 approves) and additions to the ontology (L1 and L2 approve). People untick what is wrong, and the batch is then read with the result. People can also add items themselves on the Knowledge page.

## Building phase

Approvals can be switched to admin only (`CGS_APPROVALS=admin`) while the first taxonomy and ontology are built. Pictures and scans are read by OCR and an optional vision model, search combines keywords with an optional embedding model, and drafts from Copilot can be imported and checked.

## How a batch works

1. A user uploads files and gives the node type, vendor and date the documents describe.
2. Credentials are masked. Duplicate files and unchanged sections are skipped.
3. Tables and configs are read by code. A new layout needs one L1 approval.
4. Qwen extracts facts from the text of documents.
5. Code checks each quote, value and name. Llama checks the doubtful ones.
6. Scout proposes ontology changes for concepts found in 2 or more documents.
7. Confident facts are published as a numbered release.
8. People answer the remaining questions in Review, and each answer publishes straight away.

**Expected time (estimates, not measured):** about 1 hour for six 20-page documents and 3–4 hours for six 100-page documents, with two Qwen replicas. One replica takes roughly twice as long.

## What is built

| Portal page | Purpose |
|---|---|
| Batches | Upload and follow progress |
| Review | Comment, let CGS try again with the comment, or approve layouts, doubtful facts, conflicts, duplicates, new terms and ontology changes |
| Knowledge | Items with facts and sources, releases, and adding to the taxonomy and ontology. Table layouts can be read again, which also undoes a decision |
| Metrics | Licensed capacity, used capacity, capacity utilisation, node count |
| Ask | Questions answered from metrics, the graph or documents, with sources |
| Settings | Address, model name, context length, parallel requests and API key for each model |

**Settings rules:** only an admin can change models, only internal addresses are accepted, and API keys are encrypted and never shown again. Tick **Turn off thinking** for Qwen3.

### Test results

- 67 automated tests pass. They do not cover the Settings page.
- The test batch caught an invented fact, a plan stated as fact, one node under two names, and two documents that disagreed on a software version.
- In Settings, Test, Save, access rules and the internal-address rule were checked by hand. **Find models** has not been tested.
- The stand-in models follow fixed patterns, so these results say nothing about the accuracy of the real models.

### Main files

| Path | Purpose |
|---|---|
| `cgs/pipeline.py` | Runs a batch |
| `cgs/parse.py`, `cgs/mask.py` | Read files and mask credentials |
| `cgs/facts.py` | The only code that changes facts |
| `cgs/review.py` | What each review answer does |
| `cgs/semantic.py` | Metrics, graph, search and Ask |
| `cgs/models.py`, `cgs/llm.py`, `cgs/check.py` | Model settings, calls and tests |
| `config/` | Starting taxonomy and ontology, metrics and approvers |
| `tools/evaluate.py`, `evaluation/` | Measures accuracy against documents you have labelled |
| `tools/import_workbook.py` | Builds the taxonomy from the document inventory workbook |
| `deploy/openshift.yaml` | OpenShift file, out of date |

The README also predates the Settings page. Its model setup and OpenShift steps need updating.

## OpenShift deployment: waiting for approval

An automatic safety check blocked the change that would have updated the deployment. The reason given was "Undermining Oversight", with no detail. Nothing has been changed on any cluster.

With the current file, nobody would be an admin, so Settings would be read-only, and API keys could not be saved.

Proposed changes, to project files only:

1. Add `deploy/deploy.sh`, run by the user. It creates the project, random passwords and an encryption key, and sets the admin, L1 and L2 names.
2. Replace `deploy/openshift.yaml`. The new file adds the admin role, limits sign-in to people who can view the project, lets only the app reach the database, and trusts internal certificates.
3. Read the approver list from OpenShift, and keep Settings working if the encryption key is lost.
4. Add tests for Settings and update the README.

## Known gaps

- No access rules per document. Everyone who signs in sees everything.
- No virus scanning.
- EMF and WMF pictures cannot be opened.
- A fact that a newer document no longer mentions stays until someone corrects it.
- No OWL, SHACL or SPARQL export, and no rollback to an earlier release.
- Two tables that touch in one Excel sheet are not separated. A blank row or column between them is needed.
- Unusual password formats may escape masking. Check a few real configs first.

## Outside review of the design

| Recommendation | Decision |
|---|---|
| Accuracy test set, split-screen review, name matching before extraction, several tables per sheet | **Built** |
| Search by meaning (embeddings), Docling for scans and complex PDFs, stronger secret detection | Next. The first two need model files inside the cluster |
| Virus scan, metrics managed in the UI, OWL and SHACL export | After the first real batch |
| OpenShift groups for admin, L1 and L2, and blocked outbound traffic | Added to the deployment proposal |
| Strict JSON from models, code checks before the verifier, metrics outside the code, OAuth sign-in | Already in place |
| Accept quotes that match 90% | Rejected: "15.0" and "15.1" would count as the same |
| Presidio, `ltree`, React rewrite | Rejected: little benefit here |
| Retire Scout, or replace Llama 8B | Decide with the accuracy report |

## Next steps

| # | Action | Owner |
|---|---|---|
| 1 | Approve or change the OpenShift proposal above | User |
| 2 | Update and check the deployment files | Claude, after approval |
| 3 | Name the admin, L1 and L2 approvers | User |
| 4 | Load the taxonomy from the inventory workbook | User |
| 5 | Deploy, then enter and test the three models in Settings | User |
| 6 | Upload six different documents about one node type, such as PCRF | User |
| 7 | Label those documents, run `tools/evaluate.py`, then choose what to build next | Both |

**Target for the first version:** six PCRF documents published within one day, at least 90% of sampled facts correct, and 10 real questions answered with sources.

## Open questions

1. Which 5–10 metrics do teams and management ask for most, and what are their formulas?
2. Which 20 questions should the system be able to answer?
3. Does `lscpu` confirm 2 sockets with 20 cores each?
4. At what precision is Scout running, and how many Qwen replicas are there?
5. Do Meta's Llama licence terms apply to the group, given the limit of 700 million monthly users? Legal should confirm.
