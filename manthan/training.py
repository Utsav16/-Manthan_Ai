"""Teach the model your data (optional).

1. export_dataset  -> training/train.jsonl from your 👍 answers, your corrections and
                      exam questions with the exact SQL (so the model learns your tables).
2. Kaggle notebook -> LoRA fine-tune of Qwen3 4B on a free GPU with Unsloth, exported as GGUF.
3. import_gguf     -> `ollama create` the tuned model; Pariksha decides if it is better.

Training data leaves your computer only if you upload it to Kaggle yourself.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

from manthan.brain import SQL_SYSTEM, SQL_TIPS, SYSTEM, TOOL_CALC, TOOL_REMEMBER, TOOL_SEARCH, TOOL_SQL
from manthan.exam import make_questions
from manthan.ollama import Ollama, find_ollama_binary
from manthan.tables import QueryError, TableStore, schema_text

BASE_HF_MODEL = "unsloth/Qwen3-4B-Instruct-2507"


def _norm_messages(messages: list[dict]) -> list[dict]:
    """Ollama message format -> Hugging Face chat-template format."""
    out = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            out.append({"role": "tool", "name": m.get("tool_name") or m.get("name") or "tool",
                        "content": str(m.get("content") or "")})
        elif role == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {"raw": args}
                calls.append({"type": "function", "function": {"name": fn.get("name"), "arguments": args}})
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif role in ("user", "assistant", "system"):
            out.append({"role": role, "content": str(m.get("content") or "")})
    return out


def system_prompt(store, settings, blocked: set[str] | None = None) -> tuple[str, list[dict]]:
    tables = [t for t in store.tables() if t["name"].lower() not in (blocked or set())]
    has_docs = any(f["kind"] == "doc" for f in store.files())
    system = SYSTEM.format(
        today=dt.date.today().strftime("%A, %d %B %Y"), deep="", sql_tips=SQL_TIPS if tables else "",
        memory="(not used here)",
        tables=("Tables you can query with run_sql:\n" + schema_text(tables[:8], settings.number_style))
        if tables else "There are no tables yet.")
    tools = ([TOOL_SQL] if tables else []) + [TOOL_CALC] + ([TOOL_SEARCH] if has_docs else []) + [TOOL_REMEMBER]
    return system, tools


def sql_system_prompt(store, settings, blocked: set[str] | None = None) -> str:
    tables = [t for t in store.tables() if t["name"].lower() not in (blocked or set())]
    return SQL_SYSTEM.format(schema=schema_text(tables[:8], settings.number_style),
                             today=dt.date.today().strftime("%d %B %Y"))


def export_dataset(store, tables: TableStore, settings, out_dir: Path, n_synthetic: int = 300,
                   blocked: set[str] | None = None) -> dict:
    """Two kinds of examples, matching the two model calls Manthan makes:
    * "sql":    question -> {"sql": ...}   (the step small models most need to learn)
    * "answer": question + exact SQL results (+ passages) -> a short, grounded answer
    They come from your feedback (👍 answers, corrections) and from exam questions with exact SQL."""
    out_dir.mkdir(parents=True, exist_ok=True)
    system, tools = system_prompt(store, settings, blocked)
    sql_system = sql_system_prompt(store, settings, blocked)
    has_docs = any(f["kind"] == "doc" for f in store.files())
    records, n_feedback, n_synth = [], 0, 0

    blocked = {b.lower() for b in (blocked or set())}

    def uses_blocked(meta: dict) -> bool:  # answers built on a database that is not allowed in training
        text = " ".join(str((t.get("args") or {}).get("sql") or "") for t in meta.get("tools", [])).lower()
        return any(b in text for b in blocked)

    for pair in store.feedback_pairs():
        meta = pair.get("meta") or {}
        if blocked and uses_blocked(meta):
            continue
        trace = meta.get("trace")
        final = pair["correction"] if pair.get("correction") else (pair["answer"] if pair["rating"] > 0 else None)
        if not trace or not final:
            continue
        msgs = [{"role": "system", "content": trace.get("system") or system}] + _norm_messages(trace["messages"])
        msgs.append({"role": "assistant", "content": final})
        records.append({"messages": msgs, "tools": tools, "source": "feedback", "kind": "answer"})
        n_feedback += 1
        if pair["rating"] > 0:  # a good answer means its SQL was good too
            for t in meta.get("tools", []):
                if t.get("by") == "manthan" and t.get("ok"):
                    records.append({"messages": [{"role": "system", "content": sql_system},
                                                 {"role": "user", "content": pair["question"]},
                                                 {"role": "assistant", "content": json.dumps({"sql": t["args"]["sql"]})}],
                                    "source": "feedback", "kind": "sql"})
                    break

    allowed_tables = [t for t in store.tables() if t["name"].lower() not in blocked]
    questions = make_questions(tables, allowed_tables, n=n_synthetic, seed=11, style=settings.number_style)
    for q in questions:
        try:
            res = tables.query(q.sql, max_rows=50)
        except QueryError:
            continue
        records.append({"messages": [{"role": "system", "content": sql_system},
                                     {"role": "user", "content": q.question},
                                     {"role": "assistant", "content": json.dumps({"sql": q.sql})}],
                        "source": "exam", "kind": "sql"})
        user = (q.question + "\n\n---\nResults from the user's tables (SQL run by Manthan; these numbers are exact):\n"
                + f"```sql\n{q.sql}\n```\n{res.as_text(30)}\n({len(res.rows)} rows)"
                + ("\n\n---\nPassages from the user's files (cite as [S1], [S2] …):\n(no matching passages)"
                   if has_docs else ""))
        records.append({"messages": [{"role": "system", "content": system}, {"role": "user", "content": user},
                                     {"role": "assistant", "content": q.answer_text}],
                        "tools": tools, "source": "exam", "kind": "answer"})
        n_synth += 1

    path = out_dir / "train.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out_dir / "manthan_train.ipynb").write_text(json.dumps(kaggle_notebook(), indent=1), encoding="utf-8")
    (out_dir / "HOW_TO_TRAIN.md").write_text(HOW_TO, encoding="utf-8")
    return {"path": str(path), "folder": str(out_dir), "examples": len(records), "from_feedback": n_feedback,
            "from_exam": n_synth}


HOW_TO = """# Train Manthan on your data (free Kaggle GPU)

1. Go to kaggle.com -> Datasets -> New dataset. Upload `train.jsonl` from this folder.
   Keep it **Private**. Name it `manthan-training-data`.
2. Go to kaggle.com -> Code -> New notebook -> File -> Import notebook -> pick `manthan_train.ipynb`.
3. In the notebook: Add data -> your `manthan-training-data` dataset. Settings -> Accelerator -> GPU T4,
   Internet -> On. Then Run all (about 1 hour for a few hundred examples).
4. Download `manthan-tuned.Q4_K_M.gguf` from the notebook's Output tab.
5. In Manthan: Settings -> Training -> Import tuned model, pick the .gguf file.
   Manthan runs the Pariksha exam on the old and the new model and only suggests switching if the new one scores higher.

Only do this with data you are allowed to upload to Kaggle (Google Cloud). Work data usually is not.
"""


def _cell(kind: str, text: str) -> dict:
    cell = {"cell_type": kind, "metadata": {}, "source": text.strip("\n").splitlines(keepends=True)}
    if kind == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


def kaggle_notebook() -> dict:
    cells = [
        _cell("markdown", """
# Manthan: LoRA fine-tune on your own data
Fine-tunes **Qwen3 4B Instruct** with LoRA (Unsloth) on `train.jsonl` exported by Manthan, then saves a
4-bit **GGUF** that Ollama can run. Needs: GPU T4 accelerator, Internet on, your dataset attached.
"""),
        _cell("code", """
%pip install -q unsloth
"""),
        _cell("code", f"""
import glob, json, os
from unsloth import FastLanguageModel

BASE = "{BASE_HF_MODEL}"
MAX_LEN = 4096
model, tokenizer = FastLanguageModel.from_pretrained(BASE, max_seq_length=MAX_LEN, load_in_4bit=True)
model = FastLanguageModel.get_peft_model(
    model, r=16, lora_alpha=32, lora_dropout=0, bias="none",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    use_gradient_checkpointing="unsloth", random_state=7)
"""),
        _cell("code", """
from datasets import Dataset

path = glob.glob("/kaggle/input/**/train.jsonl", recursive=True)[0]
rows = [json.loads(line) for line in open(path, encoding="utf-8")]
texts = [tokenizer.apply_chat_template(r["messages"], tools=r.get("tools"), tokenize=False) for r in rows]
texts = [t for t in texts if len(tokenizer(t).input_ids) <= MAX_LEN]
print(len(texts), "examples")
print(texts[0][:1500])
ds = Dataset.from_dict({"text": texts})
"""),
        _cell("code", """
from trl import SFTConfig, SFTTrainer
from unsloth.chat_templates import train_on_responses_only

steps_per_epoch = max(1, len(ds) // 8)
trainer = SFTTrainer(
    model=model, tokenizer=tokenizer, train_dataset=ds,
    args=SFTConfig(dataset_text_field="text", max_seq_length=MAX_LEN, per_device_train_batch_size=2,
                   gradient_accumulation_steps=4, num_train_epochs=2, learning_rate=2e-4, warmup_steps=5,
                   logging_steps=5, optim="adamw_8bit", weight_decay=0.01, lr_scheduler_type="linear",
                   seed=7, output_dir="outputs", report_to="none"))
# learn only the assistant turns, not the system prompt / question / tool results
trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\\n",
                                  response_part="<|im_start|>assistant\\n")
stats = trainer.train()
print(stats)
"""),
        _cell("code", """
model.save_pretrained_gguf("manthan-tuned", tokenizer, quantization_method="q4_k_m")
for f in glob.glob("manthan-tuned*/*.gguf") + glob.glob("*.gguf"):
    print(f, round(os.path.getsize(f) / 1e9, 2), "GB")
"""),
    ]
    return {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                                         "name": "python3"},
                                          "language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5}


def import_gguf(gguf: Path, name: str, base_model: str, ollama: Ollama) -> str:
    """Register a fine-tuned GGUF with Ollama, reusing the base model's chat template."""
    gguf = gguf.expanduser().resolve()
    if not gguf.is_file() or gguf.suffix.lower() != ".gguf":
        raise ValueError("Pick a .gguf file")
    binary = find_ollama_binary()
    if not binary:
        raise RuntimeError("Ollama is not installed")
    info = ollama.show(base_model)
    lines = [f"FROM {gguf}"]
    template = info.get("template") or ""
    if template and '"""' not in template:
        lines.append(f'TEMPLATE """{template}"""')
    for line in (info.get("parameters") or "").splitlines():
        key, _, value = line.strip().partition(" ")
        if key and value.strip():
            lines.append(f"PARAMETER {key} {value.strip()}")
    modelfile = gguf.parent / f"{gguf.stem}.Modelfile"
    modelfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    proc = subprocess.run([binary, "create", name, "-f", str(modelfile)], capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "ollama create failed").strip()[-600:])
    return name


def kaggle_available() -> bool:
    return shutil.which("kaggle") is not None
