#!/usr/bin/env node
/**
 * Offline Node.js ONNX runner for `@receptron/laya` (`laya-multilingual`).
 *
 * Loads a local ONNX bundle strictly via `Laya.load({ modelDir })` (zero network
 * access) and executes `choice` / `score` / `noul` primitives via `decide()`
 * (which delegates to `@receptron/laya`'s `laya.systemOne(state, questions)`).
 *
 * Output contract (`[C-SCORE-CONFIDENCE]`):
 *   - `score`: expected ordinal level / relevance value (only on `score` answers)
 *   - `answer_confidence`: max(p) abstention basis (present on EVERY primitive)
 *   - `entropy_confidence`: 1 - H(p)/log(K) (distinct from both `score` and `answer_confidence`)
 *
 * Exit codes:
 *   0 = success
 *   1 = runtime / model bundle error
 *   2 = CLI usage or input schema error
 */

import { access, readFile } from "node:fs/promises";
import { constants as fsConstants } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const REQUIRED_BUNDLE_FILES = [
  "laya.onnx",
  "laya.onnx.data",
  "laya_config.json",
  "tokenizer/tokenizer.json",
  "tokenizer/tokenizer_config.json",
];

const VALID_TYPES = new Set(["choice", "score", "noul"]);

function repoRootFromSelf() {
  const here = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(here, "../../..");
}

function defaultModelDir(repoRoot) {
  if (process.env.KEVH_LAYA_MODEL_DIR) {
    return path.resolve(process.env.KEVH_LAYA_MODEL_DIR);
  }
  const modelsBase = process.env.KEVH_MODELS_DIR
    ? path.resolve(process.env.KEVH_MODELS_DIR)
    : path.join(repoRoot, ".models");
  return path.join(modelsBase, "laya-multilingual");
}

function usage() {
  process.stderr.write(
    [
      "Usage: node src/kevh/clients/laya_runner.mjs [options]",
      "",
      "Options:",
      "  --model-dir <path>   Local laya-multilingual ONNX bundle directory",
      "  --input <file>       JSON file containing { state, questions }",
      "  --json <string>      Inline JSON string containing { state, questions }",
      "  --validate-only      Validate CLI args & input JSON without loading ONNX",
      "  -h, --help           Show this help message",
      "",
      "If neither --input nor --json is given, reads JSON from stdin.",
      "",
    ].join("\n")
  );
}

function parseArgs(argv) {
  const opts = {
    modelDir: null,
    inputFile: null,
    inlineJson: null,
    validateOnly: false,
    help: false,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "-h" || arg === "--help") {
      opts.help = true;
    } else if (arg === "--validate-only") {
      opts.validateOnly = true;
    } else if (arg === "--model-dir") {
      if (i + 1 >= argv.length) throw { code: 2, message: "Missing value for --model-dir" };
      opts.modelDir = path.resolve(argv[++i]);
    } else if (arg === "--input") {
      if (i + 1 >= argv.length) throw { code: 2, message: "Missing value for --input" };
      opts.inputFile = argv[++i];
    } else if (arg === "--json") {
      if (i + 1 >= argv.length) throw { code: 2, message: "Missing value for --json" };
      opts.inlineJson = argv[++i];
    } else {
      throw { code: 2, message: `Unknown argument: ${arg}` };
    }
  }
  return opts;
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function validatePayload(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw { code: 2, message: "Input JSON must be an object with 'state' and 'questions'." };
  }
  if (!("state" in payload)) {
    throw { code: 2, message: "Input JSON missing required 'state' field." };
  }
  const { questions } = payload;
  if (!questions || typeof questions !== "object" || Array.isArray(questions)) {
    throw { code: 2, message: "Input JSON missing non-empty 'questions' object." };
  }
  const entries = Object.entries(questions);
  if (entries.length === 0) {
    throw { code: 2, message: "'questions' must contain at least one question." };
  }
  for (const [qid, q] of entries) {
    if (!q || typeof q !== "object" || !VALID_TYPES.has(q.type)) {
      throw { code: 2, message: `Question '${qid}' has unsupported or missing type.` };
    }
    if (q.type === "choice") {
      const okObj = q.criteria && typeof q.criteria === "object" && !Array.isArray(q.criteria) && Object.keys(q.criteria).length > 0;
      const okArr = Array.isArray(q.criteria) && q.criteria.length > 0;
      if (!okObj && !okArr) {
        throw { code: 2, message: `Choice question '${qid}' requires non-empty criteria.` };
      }
    } else if (q.type === "score") {
      if (!Array.isArray(q.criteria) || q.criteria.length === 0) {
        throw { code: 2, message: `Score question '${qid}' requires non-empty criteria array.` };
      }
    }
  }
}

async function verifyBundleOffline(modelDir) {
  for (const rel of REQUIRED_BUNDLE_FILES) {
    const full = path.join(modelDir, rel);
    try {
      await access(full, fsConstants.R_OK);
    } catch {
      throw {
        code: 1,
        message: `Offline ONNX bundle incomplete; missing '${rel}' in modelDir.`,
      };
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

  // raw.type === "score" — strictly separate `score` from `answer_confidence`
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

/**
 * Compatibility wrapper: `@receptron/laya@0.2.0` exposes `laya.systemOne(state, questions)`
 * (rather than `laya.decide`). Calling `decide` dispatches to `decide` if present on a
 * future version, otherwise `systemOne`.
 */
export async function decide(laya, state, questions) {
  if (typeof laya.decide === "function") {
    return laya.decide(state, questions);
  }
  if (typeof laya.systemOne === "function") {
    return laya.systemOne(state, questions);
  }
  throw { code: 1, message: "Loaded Laya instance exposes neither decide() nor systemOne()." };
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    usage();
    process.exit(0);
  }

  const repoRoot = repoRootFromSelf();
  const modelDir = opts.modelDir ?? defaultModelDir(repoRoot);

  let rawInput;
  if (opts.inlineJson !== null) {
    rawInput = opts.inlineJson;
  } else if (opts.inputFile !== null) {
    try {
      rawInput = await readFile(opts.inputFile, "utf8");
    } catch (err) {
      throw { code: 2, message: `Failed to read --input file: ${err.message}` };
    }
  } else {
    rawInput = await readStdin();
  }

  if (!rawInput || !rawInput.trim()) {
    throw { code: 2, message: "Empty JSON input; provide { state, questions } via --json, --input, or stdin." };
  }

  let payload;
  try {
    payload = JSON.parse(rawInput);
  } catch (err) {
    throw { code: 2, message: `Invalid JSON input: ${err.message}` };
  }
  validatePayload(payload);

  if (opts.validateOnly) {
    process.stdout.write(
      JSON.stringify({
        status: "valid",
        question_ids: Object.keys(payload.questions),
      }) + "\n"
    );
    process.exit(0);
  }

  await verifyBundleOffline(modelDir);

  const layaEntry = path.join(repoRoot, "node_modules/@receptron/laya/dist/index.js");
  try {
    await access(layaEntry, fsConstants.R_OK);
  } catch {
    throw { code: 1, message: "@receptron/laya is not installed; run scripts/install_laya.sh first." };
  }

  const { Laya } = await import(pathToFileURL(layaEntry).href);

  const tLoad0 = performance.now();
  const laya = await Laya.load({ modelDir });
  const loadMs = Math.round((performance.now() - tLoad0) * 100) / 100;

  try {
    const tInfer0 = performance.now();
    const res = await decide(laya, payload.state, payload.questions);
    const inferMs = Math.round((performance.now() - tInfer0) * 100) / 100;

    const answers = {};
    for (const qid of Object.keys(payload.questions)) {
      answers[qid] = normalizeLayaAnswer(qid, res.answers?.[qid]);
    }

    process.stdout.write(
      JSON.stringify({
        model: "laya-multilingual",
        backend: "onnxruntime-node",
        api_method: typeof laya.decide === "function" ? "decide" : "systemOne",
        answers,
        usage: res.usage ?? { input_tokens: 0, output_tokens: 0 },
        load_latency_ms: loadMs,
        infer_latency_ms: inferMs,
      }) + "\n"
    );
  } finally {
    await laya.close();
  }
}

const isMain =
  process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));

if (isMain) {
  main().catch((err) => {
    const code = typeof err?.code === "number" ? err.code : 1;
    const msg = err?.message ?? String(err);
    process.stderr.write(`[ERROR] ${msg}\n`);
    process.exit(code);
  });
}
