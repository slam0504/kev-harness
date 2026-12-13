#!/usr/bin/env node
/**
 * Persistent offline ONNX batch worker for `@receptron/laya` (`laya-multilingual`).
 *
 * Loads the local ONNX bundle once via `Laya.load({ modelDir })`, reuses `decide()`
 * exported from `src/kevh/clients/laya_runner.mjs`, and processes newline-delimited
 * JSON requests on stdin (`{ sample_id, state, questions }`), writing one normalized
 * JSON result per line to stdout with identical semantics to `laya_runner.mjs`.
 */

import { access } from "node:fs/promises";
import { constants as fsConstants } from "node:fs";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath, pathToFileURL } from "node:url";

import { decide } from "../clients/laya_runner.mjs";

const REQUIRED_BUNDLE_FILES = [
  "laya.onnx",
  "laya.onnx.data",
  "laya_config.json",
  "tokenizer/tokenizer.json",
  "tokenizer/tokenizer_config.json",
];

const VALID_TYPES = new Set(["choice", "score", "noul"]);

function parseArgs(argv) {
  const opts = { modelDir: null, layaEntry: null };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--model-dir") {
      if (i + 1 >= argv.length) throw { code: 2, message: "Missing value for --model-dir" };
      opts.modelDir = path.resolve(argv[++i]);
    } else if (arg === "--laya-entry") {
      if (i + 1 >= argv.length) throw { code: 2, message: "Missing value for --laya-entry" };
      opts.layaEntry = path.resolve(argv[++i]);
    } else {
      throw { code: 2, message: `Unknown argument: ${arg}` };
    }
  }
  return opts;
}

function repoRootFromSelf() {
  const here = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(here, "../../..");
}

async function resolveLayaEntry(repoRoot, explicitEntry) {
  if (explicitEntry) {
    await access(explicitEntry, fsConstants.R_OK);
    return explicitEntry;
  }
  const candidates = [];
  if (process.env.NODE_PATH) {
    for (const part of process.env.NODE_PATH.split(path.delimiter)) {
      if (part.trim()) {
        candidates.push(path.join(path.resolve(part.trim()), "@receptron/laya/dist/index.js"));
      }
    }
  }
  candidates.push(path.join(repoRoot, "node_modules/@receptron/laya/dist/index.js"));
  candidates.push(path.resolve(repoRoot, "../kev-harness/node_modules/@receptron/laya/dist/index.js"));

  for (const cand of candidates) {
    try {
      await access(cand, fsConstants.R_OK);
      return cand;
    } catch {
      // continue searching
    }
  }
  throw { code: 1, message: "@receptron/laya/dist/index.js not found in NODE_PATH or local node_modules." };
}

async function verifyBundleOffline(modelDir) {
  for (const rel of REQUIRED_BUNDLE_FILES) {
    const full = path.join(modelDir, rel);
    try {
      await access(full, fsConstants.R_OK);
    } catch {
      throw { code: 1, message: `Offline ONNX bundle incomplete; missing '${rel}' in modelDir.` };
    }
  }
}

function round6(x) {
  return Math.round(Number(x) * 1e6) / 1e6;
}

function entropyConfidence(probs) {
  const clean = probs.map((v) => Math.max(0, Number(v)));
  const total = clean.reduce((a, b) => a + b, 0);
  const k = clean.length;
  if (k <= 1) return 1.0;
  const norm = total > 0 ? clean.map((v) => v / total) : clean.map(() => 1 / k);
  let h = 0;
  for (const p of norm) {
    if (p > 0) h -= p * Math.log(p);
  }
  return round6(Math.max(0, Math.min(1, 1 - h / Math.log(k))));
}

function normalizeLayaAnswer(qid, raw) {
  if (!raw || typeof raw !== "object" || !VALID_TYPES.has(raw.type)) {
    throw { code: 1, message: `Malformed Laya answer for '${qid}'.` };
  }
  if (raw.type === "noul") {
    const pTrue = Math.max(0, Math.min(1, Number(raw.noul)));
    const pFalse = round6(1 - pTrue);
    const probs = { false: pFalse, true: round6(pTrue) };
    const ansConf =
      typeof raw.answer_confidence === "number"
        ? round6(raw.answer_confidence)
        : round6(Math.max(pTrue, pFalse));
    return {
      question_id: qid,
      type: "noul",
      noul: round6(pTrue),
      probabilities: probs,
      answer_confidence: ansConf,
      entropy_confidence: entropyConfidence([pFalse, pTrue]),
      raw_confidence: null,
    };
  }

  const probsMap = {};
  for (const [k, v] of Object.entries(raw.probabilities ?? {})) {
    probsMap[String(k)] = round6(v);
  }
  const probsSeq = Object.values(probsMap);
  const ansConf =
    typeof raw.answer_confidence === "number"
      ? round6(raw.answer_confidence)
      : round6(Math.max(...probsSeq));
  const entConf =
    typeof raw.confidence === "number" ? round6(raw.confidence) : entropyConfidence(probsSeq);

  if (raw.type === "choice") {
    return {
      question_id: qid,
      type: "choice",
      choice: String(raw.choice),
      probabilities: probsMap,
      answer_confidence: ansConf,
      entropy_confidence: entConf,
      raw_confidence: typeof raw.confidence === "number" ? round6(raw.confidence) : null,
    };
  }

  return {
    question_id: qid,
    type: "score",
    score: round6(raw.score),
    legend: raw.legend ?? null,
    probabilities: probsMap,
    answer_confidence: ansConf,
    entropy_confidence: entConf,
    raw_confidence: typeof raw.confidence === "number" ? round6(raw.confidence) : null,
  };
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const repoRoot = repoRootFromSelf();
  const modelDir =
    opts.modelDir ??
    (process.env.KEVH_LAYA_MODEL_DIR
      ? path.resolve(process.env.KEVH_LAYA_MODEL_DIR)
      : path.join(
          process.env.KEVH_MODELS_DIR ? path.resolve(process.env.KEVH_MODELS_DIR) : path.join(repoRoot, ".models"),
          "laya-multilingual"
        ));

  await verifyBundleOffline(modelDir);
  const layaEntry = await resolveLayaEntry(repoRoot, opts.layaEntry);
  const { Laya } = await import(pathToFileURL(layaEntry).href);

  const tLoad0 = performance.now();
  const laya = await Laya.load({ modelDir });
  const loadMs = Math.round((performance.now() - tLoad0) * 100) / 100;

  process.stdout.write(
    JSON.stringify({
      type: "ready",
      model: "laya-multilingual",
      backend: "onnxruntime-node",
      api_method: typeof laya.decide === "function" ? "decide" : "systemOne",
      load_latency_ms: loadMs,
    }) + "\n"
  );

  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  try {
    for await (const line of rl) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      const payload = JSON.parse(trimmed);
      const t0 = performance.now();
      const res = await decide(laya, payload.state, payload.questions);
      const inferMs = Math.round((performance.now() - t0) * 100) / 100;

      const answers = {};
      for (const qid of Object.keys(payload.questions)) {
        answers[qid] = normalizeLayaAnswer(qid, res.answers?.[qid]);
      }

      process.stdout.write(
        JSON.stringify({
          type: "result",
          sample_id: payload.sample_id ?? null,
          answers,
          usage: res.usage ?? { input_tokens: 0, output_tokens: 0 },
          infer_latency_ms: inferMs,
        }) + "\n"
      );
    }
  } finally {
    rl.close();
    await laya.close();
  }
}

main().catch((err) => {
  const code = typeof err?.code === "number" ? err.code : 1;
  const msg = err?.message ?? String(err);
  process.stderr.write(`[ERROR] ${msg}\n`);
  process.exit(code);
});
