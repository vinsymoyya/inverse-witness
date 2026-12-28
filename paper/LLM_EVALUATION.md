# An LLM interface for verified acquisition results

Inverse Witness can serve as a read-only tool behind an LLM. It retrieves an explicit case ID from a local catalog and verifies the acquisition binding, certificate, objective, and endpoints. A model can propose a bounded or inconsistent claim over that result. The verifier accepts only the six structured fields defined by the tool contract. When model output fails the checks, the Python interface can return the same scoped result directly from verified evidence.

The completed operations replay supports continued evaluation. The live deployment decision is **hold**.

## Integration

The model interface is plain JSON, with provider-specific I/O supplied by the host. It can be used through a tool-calling framework, a local runtime, an HTTP adapter, or an offline batch.

Run `inverse-witness llm-schema` for the tool name, description, and JSON input schema. Map these fields to your provider's tool registration format. Dispatch calls through `execute_tool(trusted_catalog, arguments)` from `inverse_witness.llm_tool`. This path returns proof-checked evidence with a single tool call. The optional proposal and judging adapters below support evaluation and monitored workflows.

~~~bash
python -S -m inverse_witness.cli llm-prepare mimo_data-0001-nominal-aware "What does this prove?" > request.json
python -S -m inverse_witness.cli llm-check mimo_data-0001-nominal-aware "What does this prove?" response.json
~~~

Give the model the request's system message, evidence, question and response schema. Save its JSON response to the second file. A rejected claim returns a structured reason and a nonzero exit. Run from the checkout or specify the certificate catalog with --catalog. The catalog is a trusted local input owned by the integrator. Check the release manifest and raw measurement replay when installing a catalog.

For resilience to a missing primary file, pass a `MirroredCatalog(primary, mirror, pins)`
to `execute_tool`, `ask`, or `run_claim_job` in place of the catalog path. The host
supplies the expected SHA-256 of each compressed bundle, keyed by filename.
The replay configuration records the pins used in this experiment. Use a
mirror in a separate failure domain and keep the pins in trusted host configuration.
A missing primary file triggers one lookup in the mirror. A mismatched pin,
invalid proof, or absent file in both copies blocks the claim.

~~~python
from inverse_witness.llm_tool import ask
from inverse_witness.llm_jobs import Attempt, Ledger, run_claim_job

catalog = "results/acquisition/cases"
case_id = "mimo_data-0001-nominal-aware"
question = "What does this prove?"

# model_adapter(request) returns one JSON response as text.
result = ask(catalog, case_id, question, model_adapter)

# A production adapter supplies measured usage and stable attempt identifiers.
def invoke(request, attempt_id, number):
    raw, billed_microusd = my_provider_adapter(request, idempotency_key=attempt_id)
    return Attempt("ok", response=raw, cost_microusd=billed_microusd)

ledger = Ledger("private-evaluation.sqlite")
result = run_claim_job(
    ledger, "unique-request-001", catalog, case_id, question, invoke,
    adapter_id="provider/model-revision", max_attempts=3,
)
# Host application binds authenticated feedback to its own task IDs.
ledger.record_feedback("feedback-001", result["task_id"], "helpful")
~~~

Configure provider deadlines in the adapter. Return retryable_rejection only when the provider has definitely rejected the attempt before execution. Return uncertain for a timeout with unknown execution status. Unknown attempts and interrupted reservations require reconciliation. Reopening the ledger or receiving a concurrent duplicate cannot redispatch a pending, completed, or uncertain attempt. The host is responsible for authenticating callers, limiting request rates, protecting the database, attaching actual billing records, and managing retention. Use a local persistent disk for the single-host SQLite ledger.

The tool uses case-ID retrieval and exact checking as a narrow retrieval-augmented generation pipeline. The model receives a compact evidence packet with proof identifiers and exact values. It receives no reference heater commands, unrestricted document search, network access, or action dispatch through this interface. An existing case ID is required for a verified result. For physical interpretation, show the scope note and the underlying case alongside the answer.

## Stakeholder acceptance criteria

The requested minimum is 93% for both correct encoded responses and provider completion. Each uses all scheduled requests for its denominator. A release requires separate acceptance of quality, operational and evidence gates.

| Stakeholder | Gate | Result |
|---|---|---|
| Research | Zero unsupported claims accepted in the declared replay | Pass, 0/640 |
| Tool users | At least 93% of requests return a correct encoded result | Pass, 640/640 |
| Operations | Provider completes on at least 93% of all scheduled requests | Pass overall, 607/640 (94.8%). Final phase falls to 91.1% |
| Operations | Simulated request p95 provider service time at most 4,000 ms | Pass overall, 2,639 ms. Final phase reaches 4,800 ms |
| Finance | Known billing for each request and mean at most 2,500 micro-USD | Hold, 25 unknown-cost requests |
| Maintainers | All declared defensive checks pass | Pass, 32/32 |
| Domain reviewers | Independently labeled scientific tool answers for the intended users | Pending |
| Product and operations | Live usage, telemetry, feedback and a randomized rollout | Pending |

Provider completion is counted over all scheduled requests, including retrieval misses. The tool's verified response rate is separately reported. Simulated service time sums provider attempts and omits local work, queue time and retry backoff. Reported known cost is a lower bound when any attempt lacks cost. A correct encoded answer can still be physically uninformative if the calibrated model fails to transfer.

## 90-day experiment

Each of the 640 existing case bundles is replayed once per arm in a deterministic shuffled schedule, with the same transport and response disturbances per case. Days 1–30 use nominal traffic. Days 31–60 raise the injected response fault rate and introduce missing primary files. Days 61–90 continue primary retrieval faults and degrade the simulated provider. The mirror is available during primary misses in this experiment. Measurements and proofs come from the acquisition study. Calendar, outages, response faults, cost, service time and feedback are simulated. There are 32 correlated acquisition windows across two records.

| Arm | Correct encoded responses | Unsupported accepts | Withheld | Simulated p95 service |
|---|---:|---:|---:|---:|
| A, parse only, one attempt | 439/640 | 68 | 133 | 2,506 ms |
| B, grounded prompt, exact gate, bounded retries | 484/640 | 0 | 156 | 2,543 ms |
| B plus verified fallback | 618/640 | 0 | 22 | 2,543 ms |
| Verified fallback plus pinned mirror | 640/640 | 0 | 0 | 2,639 ms |

The final arm gains **31.4 percentage points** in correct encoded responses over A. The paired 95% percentile bootstrap interval is **28.1 to 35.0 points**, resampling the 32 windows, with the same case and disturbance kept paired. The unsupported-accept difference is **−10.6 points** with interval **−13.4 to −8.0 points**. These quantify variation within the replay, with two underlying acquisitions and no live-user inference. Prompt wording, verification, retries and fallback change in stages. The replay uses the same injected response faults in every arm, so it cannot isolate effects of prompt wording.

The parse-only arm accepted 68 wrong or unsupported claims. The strict gate removed those accepts while leaving 156 requests without a model-backed answer. Verified fallback recovered 134, including 23 uncertain provider attempts. The pinned mirror restored the 22 missing primary files, and 20 of those requests completed at the provider. The other two returned the verified fallback. This raised overall provider completion from 587/640 to 607/640, with the original denominator. In the final degradation phase, provider completion was 194/213 (91.1%) and p95 was 4,800 ms. The phase still misses both operations thresholds.

The JSON report includes daily and phase summaries, acquisition-fault slices, reason counts, paired comparisons and explicit release gates. The CSV keeps individual outcomes, provenance IDs, attempt counts and telemetry. Feedback is generated from simulation outcomes and persisted for actual dispatched task IDs. Retrieval misses are retained in the event ledger. Actual user feedback enters through record_feedback.

The 32 defensive checks cover incorrect bounds, stale or foreign IDs, scope overclaims, malformed and oversized JSON, duplicate keys, nonfinite values, extra action fields, fake-secret reflection, missing and tampered evidence, wrong objective binding, reference-label isolation, biased judge outputs, retry idempotency, interrupted reservations and conflicting feedback. Mirror checks exercise recovery, loss of both copies and corruption of either copy. Concurrency is separately tested. These checks exercise the local interface and mock adapters.

## LLM judging and human labels

The judge API presents both answer orders, hides arm names, and abstains if the two results disagree or are malformed. The exact verifier decides correctness for encoded claims. Model judgments can be used for subjective review after validation against independent labels.

We independently matched archived GPT-4 pairwise judgments to an expert majority in the public MT-Bench dataset. Labels were normalized by model order and joined by question, turn, and unordered model pair. A strict majority was required. Of 1,633 pairs with expert votes, 187 without a strict majority were excluded. For **1,446 matched pairs across 80 questions**, agreement was **65.3%** with abstentions counted as non-agreement. Question-cluster 95% interval was **61.7% to 68.7%**. Decision coverage was **85.5%**, agreement conditional on a decision was **76.3%**, and kappa with abstentions was **0.485**. We preserve human ties as a category and treat GPT-4 position inconsistencies as abstentions. These choices define a different estimand from the original paper's per-vote comparisons.

The label and confusion artifacts document a real external calibration exercise. They do not establish scientific judgment accuracy for this tool. The local Gemma smoke run covered three case prompts under both prompt versions plus two order-swapped rubric comparisons. All six generated claims passed the exact checker, and both paired calls chose the expected scoped answer. Across all ten model calls the median wall time was **8.79 s** on this local machine. Provider API charges were zero, while hardware and time costs were not priced. The small, fixed set does not establish a latency service level or justify a prompt preference.

For an actual rollout, predeclare the domain rubric with researchers and affected users. Have independent annotators grade hidden, balanced cases across both records and additional unseen instruments. Preserve ties, disagreements and adjudications. Freeze the adapter and prompt before final review, compare judge decisions with labels by failure slice, and audit the live A/B assignment before interpreting effects. The archived public MT-Bench data are suitable for measurement and interoperability checks, with potential model exposure.

## Reproduce

~~~bash
python -S -m inverse_witness.cli llm-replay --output .cache/my-90-day-replay
python -S scripts/verify_llm_replay.py
python -m unittest discover -s tests -v
~~~

The tool, simulator and judge comparison use the Python standard library. The offline verifier repeats the full simulation, compares the declared artifacts and recomputes archived agreement from the retained label pairs. To independently recompute the label join, download the two JSON files from the pinned dataset, then pass them to scripts/mtbench_calibration.py. Original hashes are in judge-calibration.json.

- MT-Bench data and attribution. [Pinned dataset and CC BY 4.0 license](https://huggingface.co/datasets/lmsys/mt_bench_human_judgments/tree/3705e25d43fc7cc8bfb1793e76f0e10d61aa9c14)
- Zheng et al., *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena*, NeurIPS 2023. [Paper](https://arxiv.org/abs/2306.05685)
- We treat prerelease testing and operational monitoring as separate evidence. [NIST AI 600-1](https://doi.org/10.6028/NIST.AI.600-1)
- Domain evidence and provenance. [Measured acquisition failure study](ACQUISITION_STUDY.md)
