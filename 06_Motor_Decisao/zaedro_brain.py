"""
Zaedro Brain v2 — Motor Decisório Híbrido, Retroalimentação de Pesos & Sincronizador do Cofre Obsidian.

Arquitetura (Regra 15 do Google *Rules of ML*: heurísticas/políticas separadas do modelo aprendido):

  Camada 1 — Hard Vetos determinísticos (`detect_hard_vetos`): Zero_Match_Stack, Proibir_Agregadores_Jobgether,
             Regra_80_20_Senioridade e Prompt_Injection_CV. Não dependem de pesos nem do modelo estatístico.
  Camada 2 — Score:
             * < 30 feedbacks rotulados: pesos do YAML + Thompson Sampling leve (ruído ∝ 1 - confidence).
             * ≥ 30 feedbacks rotulados: Regressão Logística L2 + Platt Scaling (method="sigmoid") via
               cross-validation, com `brier_score_loss` / `log_loss` publicados no Dashboard.
             PROIBIDO por regra: calibração isotônica (< 1.000 amostras) e redes neurais (MLP).

Toda simulação registra `propensity` e `feature_vector` (anti-viés de seleção / IPW), toda escrita é atômica
e os comandos que alteram o cofre regeneram automaticamente o 00_Mapa_Neural_Zaedro.canvas.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from vault_io import (  # noqa: E402  (reexportados para compatibilidade: zb.parse_frontmatter etc.)
    apply_typed_links,
    atomic_write_text,
    ensure_phase4_frontmatter,
    frontmatter_lines,
    is_hidden,
    iter_markdown,
    parse_frontmatter,
    render_typed_links,
    relation_for,
    resolve_vault,
    update_frontmatter_fields,
    validate_flat_frontmatter,
    write_note,
    yaml_quote,
)

VAULT = resolve_vault()
DASHBOARD_NAME = "00_Dashboard_Zaedro.md"
DASHBOARD = VAULT / DASHBOARD_NAME
COMMUNITY_DIR = "11_Comunidades"

OUTCOME_SIGNALS = {
    "oferta": 1.5,
    "entrevista": 1.0,
    "avanco": 0.7,
    "sem_resposta": -0.3,
    "recusa": -0.8,
}

# ----------------------------- Motor v2 -----------------------------
APPROVE_THRESHOLD = 65.0
VETO_SCORE_CAP = 15.0
HEURISTIC_BIAS = -1.1

HARD_VETO_NEURONS = (
    "Zero_Match_Stack",
    "Proibir_Agregadores_Jobgether",
    "Regra_80_20_Senioridade",
    "Prompt_Injection_CV",
)

FEATURE_SCHEMA = "v2"
FEATURE_NAMES = (
    "match_norm",          # (match - 60) / 40, recortado em [0, 1]
    "recent_25h",          # publicada há <= 25h
    "recent_7d",           # 25h < idade <= 168h
    "stale_7d",            # idade > 168h
    "referral",            # indicação interna
    "seniority_target",    # estágio / trainee / júnior
    "seniority_pleno",     # pleno acessível
    "local_uberlandia",    # polo local
    "portfolio_strength",  # Σ(peso × confiança dos projetos válidos) / 3, recortado em [0, 1]
)
# Flags de veto NUNCA entram no feature_vector (separação estrita Camada 1 x Camada 2).

MIN_LABELED_FOR_ML = 30
MIN_CLASS_FOR_ML = 5
CALIBRATION_METHOD = "sigmoid"  # Platt Scaling. Isotônica é proibida para < 1.000 amostras.
TS_SCALE = 1.0
TS_DRAWS = 400
PROPENSITY_FLOOR = 0.05
ML_BACKEND = os.environ.get("ZAEDRO_ML_BACKEND", "auto")  # auto | sklearn | fallback

POSITIVE_OUTCOMES = {"oferta", "entrevista", "avanco"}


def clamp(val: float, low: float, high: float) -> float:
    return max(low, min(high, val))


def sanitize_slug(raw: str, max_len: int = 80) -> str:
    normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_]+", "_", normalized).strip("_")
    slug = re.sub(r"_+", "_", slug)
    return slug[:max_len].strip("_") or "item"


def _as_tags(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(t) for t in raw]
    if raw in (None, ""):
        return []
    return [str(raw)]


def load_graph(vault: Path = VAULT) -> list[dict]:
    nodes = []
    vault = Path(vault)
    for md in iter_markdown(vault):
        if is_hidden(md, vault) or md.name == DASHBOARD_NAME:
            continue
        text = md.read_text(encoding="utf-8", errors="ignore")
        meta = parse_frontmatter(text)
        links = sorted(set(re.findall(r"\[\[([^\]|#]+)", text)))
        h1 = re.search(r"^#\s+(.+)$", text, flags=re.M)
        raw_weight = meta.get("weight", 0.5)
        raw_conf = meta.get("confidence", 1.0)
        nodes.append({
            "stem": md.stem,
            "path": md,
            "rel": str(md.relative_to(vault)).replace("\\", "/"),
            "title": h1.group(1).strip() if h1 else md.stem,
            "type": str(meta.get("type", "nota")),
            "layer": str(meta.get("layer", "other")),
            "status": str(meta.get("status", "ativo")),
            "weight": float(raw_weight) if isinstance(raw_weight, (int, float)) else 0.5,
            "confidence": float(raw_conf) if isinstance(raw_conf, (int, float)) else 1.0,
            "updated": str(meta.get("updated", "")),
            "links": links,
            "tags": _as_tags(meta.get("tags")),
            "meta": meta,
        })
    return nodes


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


# =============================================================================
# CAMADA 1 — Hard Vetos determinísticos (independentes de pesos e do modelo)
# =============================================================================

def detect_hard_vetos(args) -> list[dict]:
    """Regras rígidas. Recebem apenas os parâmetros da vaga: nenhum peso, nenhum modelo."""
    vetos: list[dict] = []
    if getattr(args, "aggregator", False):
        vetos.append({"neuron": "Proibir_Agregadores_Jobgether", "reason": "Agregador proibido pela regra permanente"})
    if args.match < 75:
        vetos.append({"neuron": "Zero_Match_Stack", "reason": f"Compatibilidade técnica insuficiente ({args.match}%)"})
    if args.seniority in ("senior", "lead", "staff"):
        vetos.append({"neuron": "Regra_80_20_Senioridade", "reason": f"Senioridade fora da faixa ({args.seniority})"})
    if getattr(args, "english_fluent_required", False):
        vetos.append({"neuron": "Zero_Match_Stack", "reason": "Inglês fluente falado eliminatório"})
    if getattr(args, "prompt_injection", False):
        vetos.append({"neuron": "Prompt_Injection_CV", "reason": "Armadilha de prompt injection / texto oculto no processo"})
    return vetos


# =============================================================================
# Features (Camada 2) — sem nenhuma flag de veto
# =============================================================================

def _valid_projects(args, by_stem: dict) -> tuple[list[str], list[str]]:
    raw_projects = getattr(args, "projects", "") or ""
    seen: list[str] = []
    ignored: list[str] = []
    for proj in [p.strip() for p in raw_projects.split(",") if p.strip()]:
        if proj in seen or proj in ignored:
            continue
        node = by_stem.get(proj)
        if node and node["type"] == "projeto":
            seen.append(proj)
        else:
            ignored.append(proj)
    return seen, ignored


def extract_features(args, by_stem: dict) -> list[float]:
    projects, _ = _valid_projects(args, by_stem)
    port = sum(by_stem[p]["weight"] * by_stem[p]["confidence"] for p in projects) / 3.0
    hours = args.hours
    vec = [
        clamp((args.match - 60.0) / 40.0, 0.0, 1.0),
        1.0 if hours <= 25 else 0.0,
        1.0 if 25 < hours <= 168 else 0.0,
        1.0 if hours > 168 else 0.0,
        1.0 if getattr(args, "referral", False) else 0.0,
        1.0 if args.seniority in ("estagio", "trainee", "junior") else 0.0,
        1.0 if args.seniority == "pleno" else 0.0,
        1.0 if getattr(args, "local_uberlandia", False) else 0.0,
        clamp(port, 0.0, 1.0),
    ]
    return [round(v, 4) for v in vec]


# =============================================================================
# Modelo estatístico: Regressão Logística L2 + Platt Scaling (sklearn ou fallback puro)
# =============================================================================

def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Eliminação gaussiana com pivotamento parcial (sistemas pequenos, d <= 12)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            m[piv][col] = 1e-12
        m[col], m[piv] = m[piv], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            if f:
                for c in range(col, n + 1):
                    m[r][c] -= f * m[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][c] * x[c] for c in range(r + 1, n))) / m[r][r]
    return x


class _FallbackL2Logit:
    """Regressão logística L2 (objetivo idêntico ao do sklearn: 0.5·||β||² + C·Σ wᵢ·logloss) via Newton."""

    def __init__(self, C: float = 1.0):
        self.C = C

    def fit(self, X, y, w):
        d = len(X[0])
        self.mu = [sum(r[j] for r in X) / len(X) for j in range(d)]
        self.sd = []
        for j in range(d):
            var = sum((r[j] - self.mu[j]) ** 2 for r in X) / len(X)
            self.sd.append(math.sqrt(var) if var > 1e-12 else 1.0)
        Z = [[1.0] + self._std(r) for r in X]
        beta = [0.0] * (d + 1)
        for _ in range(100):
            grad = [0.0] * (d + 1)
            H = [[0.0] * (d + 1) for _ in range(d + 1)]
            for row, yi, wi in zip(Z, y, w):
                p = sigmoid(sum(b * x for b, x in zip(beta, row)))
                g = wi * (p - yi)
                s = wi * p * (1.0 - p)
                for j in range(d + 1):
                    grad[j] += g * row[j]
                    sj = s * row[j]
                    for k in range(j, d + 1):
                        H[j][k] += sj * row[k]
            for j in range(d + 1):
                grad[j] *= self.C
                for k in range(j, d + 1):
                    H[j][k] *= self.C
                    H[k][j] = H[j][k]
            for j in range(1, d + 1):  # intercepto não é penalizado
                grad[j] += beta[j]
                H[j][j] += 1.0
            H[0][0] += 1e-9
            step = _solve(H, grad)
            beta = [b - s for b, s in zip(beta, step)]
            if max(abs(s) for s in step) < 1e-9:
                break
        self.beta = beta
        return self

    def _std(self, r):
        return [(v - m) / s for v, m, s in zip(r, self.mu, self.sd)]

    def decision(self, r) -> float:
        z = [1.0] + self._std(r)
        return sum(b * x for b, x in zip(self.beta, z))


def _fit_platt(f: list[float], y: list[int], w: list[float]) -> tuple[float, float]:
    """Platt (1999) com alvos suavizados, como em sklearn.calibration._sigmoid_calibration. p = σ(a·f + b)."""
    n_pos = sum(1 for v in y if v == 1)
    n_neg = len(y) - n_pos
    t = [(n_pos + 1.0) / (n_pos + 2.0) if v == 1 else 1.0 / (n_neg + 2.0) for v in y]
    a, b = 1.0, math.log((n_pos + 1.0) / (n_neg + 1.0))
    for _ in range(100):
        ga = gb = haa = hab = hbb = 0.0
        for fi, ti, wi in zip(f, t, w):
            p = sigmoid(a * fi + b)
            g = wi * (p - ti)
            s = wi * p * (1.0 - p)
            ga += g * fi
            gb += g
            haa += s * fi * fi
            hab += s * fi
            hbb += s
        haa += 1e-9
        hbb += 1e-9
        da, db = _solve([[haa, hab], [hab, hbb]], [ga, gb])
        a, b = a - da, b - db
        if max(abs(da), abs(db)) < 1e-10:
            break
    return a, b


def _stratified_folds(y: list[int], k: int, seed: int = 0) -> list[list[int]]:
    rng = random.Random(seed)
    folds: list[list[int]] = [[] for _ in range(k)]
    for cls in (0, 1):
        idx = [i for i, v in enumerate(y) if v == cls]
        rng.shuffle(idx)
        for pos, i in enumerate(idx):
            folds[pos % k].append(i)
    return [sorted(f) for f in folds]


class _FallbackCalibrated:
    """Equivalente a CalibratedClassifierCV(LogisticRegression(L2), method="sigmoid", cv=k, ensemble=True)."""

    backend = "fallback"
    estimator_name = "LogisticRegression(L2, C=1.0) [Python puro] + Platt(sigmoid)"

    def __init__(self, k: int = 3, C: float = 1.0):
        self.k = k
        self.C = C

    def fit(self, X, y, w):
        self.members = []
        for test in _stratified_folds(y, self.k, seed=0):
            ts = set(test)
            tr = [i for i in range(len(y)) if i not in ts]
            lr = _FallbackL2Logit(self.C).fit([X[i] for i in tr], [y[i] for i in tr], [w[i] for i in tr])
            a, b = _fit_platt([lr.decision(X[i]) for i in test], [y[i] for i in test], [w[i] for i in test])
            self.members.append((lr, a, b))
        return self

    def predict_proba(self, rows) -> list[float]:
        return [sum(sigmoid(a * lr.decision(r) + b) for lr, a, b in self.members) / len(self.members) for r in rows]


class _SklearnCalibrated:
    backend = "sklearn"

    def __init__(self, k: int = 3, min_class: int = 5):
        self.k = k
        self.min_class = min_class

    def fit(self, X, y, w):
        import numpy as np
        from sklearn.calibration import CalibratedClassifierCV
        from sklearn.linear_model import LogisticRegression, LogisticRegressionCV
        from sklearn.model_selection import StratifiedKFold

        # Regularização L2 é o padrão de LogisticRegression(CV) (l1_ratio=0); features já estão em [0, 1].
        if self.min_class >= 12:
            base = LogisticRegressionCV(
                Cs=list(np.logspace(-2, 2, 9)),
                cv=StratifiedKFold(3, shuffle=True, random_state=0),
                l1_ratios=(0.0,),  # L2 puro, declarado explicitamente
                scoring="neg_log_loss",
                max_iter=5000,
                use_legacy_attributes=False,
            )
            self.estimator_name = "LogisticRegressionCV(L2) + CalibratedClassifierCV(method='sigmoid')"
        else:
            base = LogisticRegression(C=1.0, max_iter=5000)
            self.estimator_name = "LogisticRegression(L2, C=1.0) + CalibratedClassifierCV(method='sigmoid')"
        self.model = CalibratedClassifierCV(
            base,
            method=CALIBRATION_METHOD,
            cv=StratifiedKFold(self.k, shuffle=True, random_state=0),
        )
        self.model.fit(np.asarray(X, dtype=float), np.asarray(y, dtype=int), sample_weight=np.asarray(w, dtype=float))
        return self

    def predict_proba(self, rows) -> list[float]:
        import numpy as np

        return [float(p) for p in self.model.predict_proba(np.asarray(rows, dtype=float))[:, 1]]


def _sklearn_available() -> bool:
    try:
        import sklearn  # noqa: F401
        import numpy  # noqa: F401
    except Exception:
        return False
    return True


def brier(y: list[int], p: list[float]) -> float:
    try:
        if ML_BACKEND != "fallback" and _sklearn_available():
            from sklearn.metrics import brier_score_loss

            return float(brier_score_loss(y, p))
    except Exception:
        pass
    return sum((pi - yi) ** 2 for yi, pi in zip(y, p)) / len(y)


def logloss(y: list[int], p: list[float]) -> float:
    try:
        if ML_BACKEND != "fallback" and _sklearn_available():
            from sklearn.metrics import log_loss

            return float(log_loss(y, p, labels=[0, 1]))
    except Exception:
        pass
    eps = 1e-15
    return -sum(yi * math.log(clamp(pi, eps, 1 - eps)) + (1 - yi) * math.log(clamp(1 - pi, eps, 1 - eps)) for yi, pi in zip(y, p)) / len(y)


_MODEL_CACHE: dict = {}


def train_calibrated_model(X, y, sample_weight=None, backend: str | None = None) -> dict:
    """Treina LR L2 + Platt e mede brier/log_loss fora da amostra (CV estratificada externa, sem vazamento)."""
    backend = backend or ML_BACKEND
    w = list(sample_weight) if sample_weight is not None else [1.0] * len(y)
    y = [int(v) for v in y]
    n_pos = sum(y)
    min_class = min(n_pos, len(y) - n_pos)
    if min_class < MIN_CLASS_FOR_ML:
        raise ValueError(f"Classes insuficientes para calibração (menor classe = {min_class} < {MIN_CLASS_FOR_ML})")

    use_sklearn = backend == "sklearn" or (backend == "auto" and _sklearn_available())
    key = (tuple(map(tuple, X)), tuple(y), tuple(w), use_sklearn)
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]

    def make():
        return _SklearnCalibrated(k=3, min_class=min_class) if use_sklearn else _FallbackCalibrated(k=3)

    k_eval = min(5, min_class)
    oof = [0.0] * len(y)
    for test in _stratified_folds(y, k_eval, seed=1):
        ts = set(test)
        tr = [i for i in range(len(y)) if i not in ts]
        m = make().fit([X[i] for i in tr], [y[i] for i in tr], [w[i] for i in tr])
        for i, p in zip(test, m.predict_proba([X[i] for i in test])):
            oof[i] = p

    final = make().fit(X, y, w)
    prevalence = n_pos / len(y)
    report = {
        "backend": final.backend,
        "estimator": final.estimator_name,
        "calibration": CALIBRATION_METHOD,
        "n_samples": len(y),
        "n_positive": n_pos,
        "cv_folds": k_eval,
        "brier_score_loss": round(brier(y, oof), 4),
        "log_loss": round(logloss(y, oof), 4),
        "baseline_brier": round(brier(y, [prevalence] * len(y)), 4),
        "baseline_log_loss": round(logloss(y, [prevalence] * len(y)), 4),
        "predict": lambda fv: final.predict_proba([fv])[0],
    }
    if len(_MODEL_CACHE) > 8:
        _MODEL_CACHE.clear()
    _MODEL_CACHE[key] = report
    return report


def collect_labeled_feedback(nodes: list[dict]) -> tuple[list[list[float]], list[int], list[float]]:
    """Feedback rotulado = nota de 08_Feedback com `trust: user`, `label` (0/1) e `feature_vector` do schema atual."""
    X, y, w = [], [], []
    for n in nodes:
        if n["type"] != "feedback":
            continue
        meta = n.get("meta", {})
        if str(meta.get("trust", "")) != "user":
            continue
        fv = meta.get("feature_vector")
        label = meta.get("label")
        if not isinstance(fv, list) or len(fv) != len(FEATURE_NAMES) or label not in (0.0, 1.0):
            continue
        if str(meta.get("feature_schema", FEATURE_SCHEMA)) != FEATURE_SCHEMA:
            continue
        try:
            vec = [float(v) for v in fv]
        except ValueError:
            continue
        if not all(math.isfinite(v) for v in vec):
            continue
        p = meta.get("propensity", 1.0)
        p = clamp(float(p), PROPENSITY_FLOOR, 1.0) if isinstance(p, (int, float)) else 1.0
        X.append(vec)
        y.append(int(label))
        w.append(round(1.0 / p, 6))  # Inverse Propensity Weighting (anti-viés de seleção)
    return X, y, w


def model_status(nodes: list[dict], backend: str | None = None) -> dict:
    X, y, w = collect_labeled_feedback(nodes)
    status = {"labeled": len(X), "engine": "heuristic_ts", "report": None, "reason": ""}
    if len(X) < MIN_LABELED_FOR_ML:
        status["reason"] = f"{len(X)}/{MIN_LABELED_FOR_ML} feedbacks rotulados"
        return status
    try:
        status["report"] = train_calibrated_model(X, y, w, backend=backend)
        status["engine"] = "l2_platt"
    except ValueError as exc:
        status["reason"] = str(exc)
    return status


# =============================================================================
# evaluate_job — Camada 1 (vetos) + Camada 2 (heurística+TS ou L2+Platt)
# =============================================================================

def _ts_seed(args) -> int:
    explicit = getattr(args, "ts_seed", None)
    if explicit is not None:
        return int(explicit)
    payload = json.dumps(
        [args.company, args.title, args.match, args.seniority, args.hours, bool(getattr(args, "referral", False)),
         bool(getattr(args, "local_uberlandia", False)), getattr(args, "projects", "") or ""],
        ensure_ascii=True,
    )
    return int(hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8], 16)


def evaluate_job(args, nodes: list[dict], backend: str | None = None) -> dict:
    if not math.isfinite(args.match) or not (0.0 <= args.match <= 100.0):
        raise ValueError(f"Match inválido: {args.match}. Esperado valor entre 0 e 100.")
    if not math.isfinite(args.hours) or args.hours < 0.0:
        raise ValueError(f"Hours inválido: {args.hours}. Esperado valor >= 0.")

    by_stem = {n["stem"]: n for n in nodes}

    def w(stem: str, default: float) -> float:
        if stem in by_stem:
            return by_stem[stem]["weight"] * by_stem[stem]["confidence"]
        return default

    def conf(stem: str) -> float:
        return by_stem[stem]["confidence"] if stem in by_stem else 0.5

    # ---------------- Camada 1: Hard Vetos (determinísticos) ----------------
    hard_vetos = detect_hard_vetos(args)
    veto_reasons = [v["reason"] for v in hard_vetos]

    # Sinais inibitórios apenas para EXPLICAÇÃO visual (não entram no score da Camada 2).
    veto_signals = []
    if args.aggregator:
        veto_signals.append(("Disparo_Massa_Cego", round(w("Disparo_Massa_Cego", -0.95), 3), "Agregador detectado (ex.: Jobgether/Lensa)"))
        veto_signals.append(("Proibir_Agregadores_Jobgether", round(-abs(w("Proibir_Agregadores_Jobgether", 1.0)) * 0.5, 3), "Política permanente de bloqueio a agregadores"))
    if args.match < 75:
        veto_signals.append(("Zero_Match_Stack", round(w("Zero_Match_Stack", -1.0) * 2.0, 3), f"Aderência {args.match}% < 75% mínimo"))
    if args.seniority in ("senior", "lead", "staff"):
        veto_signals.append(("Inflacao_Titulos_Escopo", round(w("Inflacao_Titulos_Escopo", -0.9) * 2.0, 3), f"Senioridade '{args.seniority}' bloqueada (0% permitido)"))
        veto_signals.append(("Regra_80_20_Senioridade", round(-abs(w("Regra_80_20_Senioridade", 0.90)) * 0.55, 3), "Violação da distribuição 80/20 de senioridade"))
    if getattr(args, "english_fluent_required", False):
        veto_signals.append(("Zero_Match_Stack", round(w("Zero_Match_Stack", -1.0) * 1.5, 3), "Exige inglês fluente falado eliminatório"))
    if getattr(args, "prompt_injection", False):
        veto_signals.append(("Prompt_Injection_CV", round(-abs(w("Prompt_Injection_CV", -1.0)) * 2.0, 3), "Prompt injection / texto oculto detectado"))

    # ---------------- Camada 2: sinais excitatórios / contextuais ----------------
    model_signals = []
    match_norm = max(0.0, (args.match - 60.0) / 40.0)  # 60%->0, 100%->1
    model_signals.append(("Stack_Nitida_E_Deploy", round(w("Stack_Nitida_E_Deploy", 0.85) * match_norm * 2.2, 3), f"Aderência técnica {args.match}%"))

    if args.hours <= 25:
        model_signals.append(("Timing_Primeiras_24h", round(w("Timing_Primeiras_24h", 0.90) * 1.1, 3), f"Vaga recente ({args.hours}h <= 25h)"))
    elif args.hours <= 168:
        model_signals.append(("Timing_Primeiras_24h", round(w("Timing_Primeiras_24h", 0.90) * 0.35, 3), f"Vaga dentro de 7 dias ({args.hours}h)"))
    else:
        model_signals.append(("Timing_Primeiras_24h", round(-abs(w("Timing_Primeiras_24h", 0.90)) * 0.5, 3), f"Vaga antiga ({args.hours}h > 7 dias)"))

    if args.referral:
        model_signals.append(("Referrals_Multiplicador_10x", round(w("Referrals_Multiplicador_10x", 0.95) * 1.4, 3), "Com indicação / referral interno (+10x conversão)"))

    if args.seniority in ("estagio", "trainee", "junior"):
        model_signals.append(("Regra_80_20_Senioridade", round(w("Regra_80_20_Senioridade", 0.90) * 0.8, 3), f"Senioridade alvo ({args.seniority})"))
    elif args.seniority == "pleno":
        factor = 0.3 if args.match >= 85 else -0.9
        model_signals.append(("Regra_80_20_Senioridade", round(abs(w("Regra_80_20_Senioridade", 0.90)) * factor, 3), f"Pleno acessível (match {args.match}%)"))

    if args.local_uberlandia:
        model_signals.append(("Vaga_Excepcional_LEVTY", round(w("Vaga_Excepcional_LEVTY", 1.0) * 0.75, 3), "Polo local Uberlândia/MG (menor concorrência)"))

    projects, ignored_projects = _valid_projects(args, by_stem)
    for proj in projects:
        model_signals.append((proj, round(w(proj, 0.85) * 0.25, 3), f"Evidência de portfólio real alinhada ({proj})"))

    feature_vector = extract_features(args, by_stem)

    z = HEURISTIC_BIAS + sum(s[1] for s in model_signals)
    heuristic_score = round(sigmoid(z) * 100, 1)

    status = model_status(nodes, backend=backend)
    rng = random.Random(_ts_seed(args))

    def action(score: float) -> str:
        return "APROVAR" if score >= APPROVE_THRESHOLD else "REVISAR"

    if status["engine"] == "l2_platt":
        engine = "l2_platt"
        score = round(status["report"]["predict"](feature_vector) * 100, 1)
        sampled_score = score
        propensity = 1.0  # política determinística na Camada 2 calibrada
    else:
        engine = "heuristic_ts"
        score = heuristic_score
        sds = [TS_SCALE * (1.0 - clamp(conf(name), 0.0, 1.0)) * max(abs(val), 0.25) for name, val, _ in model_signals]

        def draw() -> float:
            zs = HEURISTIC_BIAS + sum(val + rng.gauss(0.0, sd) for (_, val, _), sd in zip(model_signals, sds))
            return sigmoid(zs) * 100

        sampled_score = round(draw(), 1)
        chosen = action(sampled_score)
        same = sum(1 for _ in range(TS_DRAWS) if action(draw()) == chosen)
        propensity = round(clamp(same / TS_DRAWS, PROPENSITY_FLOOR, 1.0), 3)

    if hard_vetos:
        verdict = "VETAR"
        score = min(score, VETO_SCORE_CAP)
        sampled_score = min(sampled_score, VETO_SCORE_CAP)
        propensity = 1.0  # veto determinístico: ação escolhida com probabilidade 1
    else:
        verdict = action(sampled_score)

    exploration = (not hard_vetos) and verdict != action(score)

    signals = veto_signals + model_signals
    fired_neurons = []
    for name, _, _ in signals:
        if name not in fired_neurons:
            fired_neurons.append(name)

    return {
        "title": args.title,
        "company": args.company,
        "score": score,
        "verdict": verdict,
        "veto_reasons": veto_reasons,
        "hard_vetos": hard_vetos,
        "signals": signals,
        "veto_signals": veto_signals,
        "model_signals": model_signals,
        "fired_neurons": fired_neurons,
        "ignored_projects": ignored_projects,
        "engine": engine,
        "heuristic_score": heuristic_score,
        "sampled_score": sampled_score,
        "propensity": propensity,
        "exploration": exploration,
        "feature_names": list(FEATURE_NAMES),
        "feature_vector": feature_vector,
        "labeled_feedback": status["labeled"],
        "model_report": status["report"],
        "params": {
            "match": args.match,
            "seniority": args.seniority,
            "hours": args.hours,
            "referral": bool(args.referral),
            "aggregator": bool(args.aggregator),
            "local_uberlandia": bool(args.local_uberlandia),
            "english_fluent_required": bool(args.english_fluent_required),
            "prompt_injection": bool(getattr(args, "prompt_injection", False)),
            "projects": getattr(args, "projects", "") or "",
        },
    }


def simulation_slug(res: dict, args) -> str:
    custom_slug = getattr(args, "slug", None)
    if custom_slug:
        return sanitize_slug(custom_slug)
    today_compact = date.today().isoformat().replace("-", "")
    return sanitize_slug(f"Sim_{today_compact}_{res['company']}_{res['title']}")


def save_simulation(res: dict, args, vault: Path = VAULT) -> Path:
    """Salva o resultado explicado de evaluate-job como nó Markdown em 10_Simulacoes/ (escrita atômica)."""
    today = date.today().isoformat()
    slug = simulation_slug(res, args)
    sim_dir = Path(vault) / "10_Simulacoes"
    sim_dir.mkdir(parents=True, exist_ok=True)
    p = sim_dir / f"{slug}.md"

    existing_stems = {n["stem"] for n in load_graph(vault)}

    verdict = res["verdict"]
    status_map = {"APROVAR": "aprovada", "REVISAR": "revisar", "VETAR": "vetada"}
    status = status_map.get(verdict, "registrada")
    if verdict == "VETAR":
        weight = round(-max(0.1, (100.0 - res["score"]) / 100.0), 3)
    else:
        weight = round(res["score"] / 100.0, 3)

    def label(name: str) -> str:
        return f"[[{name}]]" if name in existing_stems else f"`{name}`"

    signal_rows = ["| Neurônio | Contribuição | Explicação |", "|---|---:|---|"]
    for name, val, desc in res["signals"]:
        signal_rows.append(f"| {label(name)} | `{val:+.3f}` | {desc} |")

    veto_block = ""
    if res["veto_reasons"]:
        veto_items = "\n".join(f"- {label(v['neuron'])} — {v['reason']}" for v in res.get("hard_vetos", []))
        if not veto_items:
            veto_items = "\n".join(f"- {v}" for v in res["veto_reasons"])
        veto_block = f"\n## Vetos Ativados (Camada 1 — determinística)\n{veto_items}\n"

    feat_rows = ["| Feature | Valor |", "|---|---:|"]
    for fname, fval in zip(res.get("feature_names", []), res.get("feature_vector", [])):
        feat_rows.append(f"| `{fname}` | `{fval}` |")

    connected = []
    if "Campanha_Emprego" in existing_stems:
        connected.append("Campanha_Emprego")
    for n in res["fired_neurons"]:
        if n in existing_stems and n not in connected:
            connected.append(n)
    links_md = "\n".join(f"- [[{lk}]]" for lk in connected) if connected else "_Nenhum nó conectado._"
    params = res["params"]

    fields = {
        "type": "simulacao",
        "layer": "simulation",
        "status": status,
        "verdict": verdict,
        "score": float(res["score"]),
        "weight": weight,
        "confidence": 0.9,
        "engine": res.get("engine", "heuristic_ts"),
        "heuristic_score": float(res.get("heuristic_score", res["score"])),
        "sampled_score": float(res.get("sampled_score", res["score"])),
        "propensity": float(res.get("propensity", 1.0)),
        "exploration": bool(res.get("exploration", False)),
        "labeled_feedback": int(res.get("labeled_feedback", 0)),
        "feature_schema": FEATURE_SCHEMA,
        "updated": today,
        "trust": "agent",
        "source": "evaluate_job",
        "valid_from": today,
        "valid_to": "",
        "recorded_at": today,
        "superseded_by": "",
        "derived": True,
        "last_accessed": today,
    }
    lists = {
        "feature_vector": [float(v) for v in res.get("feature_vector", [])],
        "tags": ["simulacao", verdict.lower()],
    }
    fm = "\n".join(frontmatter_lines(fields, lists))
    engine_label = (
        "Regressão Logística L2 + Platt (sigmoid)" if res.get("engine") == "l2_platt"
        else f"Pesos YAML + Thompson Sampling ({res.get('labeled_feedback', 0)}/{MIN_LABELED_FOR_ML} feedbacks rotulados)"
    )

    body = f"""{fm}
# Simulação — {res['company']} · {res['title']}

- **Veredito:** `{verdict}` · **Score:** `{res['score']}%`
- **Parâmetros:** Match `{params['match']}%` · Senioridade `{params['seniority']}` · Publicada há `{params['hours']}h` · Referral `{params['referral']}` · Agregador `{params['aggregator']}` · Uberlândia `{params['local_uberlandia']}` · Inglês Fluente `{params['english_fluent_required']}` · Prompt Injection `{params.get('prompt_injection', False)}`
- **Motor (Camada 2):** {engine_label} · Score amostrado `{res.get('sampled_score', res['score'])}%` · Propensão `{res.get('propensity', 1.0)}` · Exploração `{res.get('exploration', False)}`
{veto_block}
## Neurônios Ativados
{chr(10).join(signal_rows)}

## Vetor de Features (`feature_schema: {FEATURE_SCHEMA}`)
{chr(10).join(feat_rows)}

## Conectada a
{links_md}
"""
    write_note(p, body.strip() + "\n")
    return p


def recalibrate_node(node_path: Path, outcome: str, learning_rate: float = 0.05) -> dict:
    """Recalibra weight e confidence no frontmatter YAML de um nó com base no feedback real (escrita atômica)."""
    if outcome not in OUTCOME_SIGNALS:
        raise ValueError(f"Outcome inválido: {outcome}. Esperado: {list(OUTCOME_SIGNALS)}")
    if not math.isfinite(learning_rate) or learning_rate <= 0.0:
        raise ValueError(f"learning_rate inválido: {learning_rate}. Esperado valor finito > 0.")

    signal = OUTCOME_SIGNALS[outcome]
    text = Path(node_path).read_text(encoding="utf-8", errors="ignore")
    meta = parse_frontmatter(text)

    old_weight = float(meta.get("weight", 0.5)) if isinstance(meta.get("weight", 0.5), (int, float)) else 0.5
    old_conf = float(meta.get("confidence", 0.9)) if isinstance(meta.get("confidence", 0.9), (int, float)) else 0.9
    layer = str(meta.get("layer", ""))

    is_inhibitory = (old_weight < 0) or (layer == "inhibitory")

    if is_inhibitory:
        new_weight = round(clamp(old_weight + learning_rate * signal, -1.0, -0.05), 3)
        conf_delta = (learning_rate * 0.5 * abs(signal)) if signal < 0 else (-learning_rate * 0.3 * abs(signal))
    else:
        new_weight = round(clamp(old_weight + learning_rate * signal, 0.05, 1.0), 3)
        conf_delta = (learning_rate * 0.5 * abs(signal)) if signal > 0 else (-learning_rate * 0.3 * abs(signal))

    new_conf = round(clamp(old_conf + conf_delta, 0.10, 1.0), 3)
    updated_text = update_frontmatter_fields(
        text,
        {"weight": new_weight, "confidence": new_conf, "updated": date.today().isoformat()},
    )
    atomic_write_text(node_path, updated_text)

    return {
        "stem": Path(node_path).stem,
        "path": node_path,
        "old_weight": old_weight,
        "new_weight": new_weight,
        "old_confidence": old_conf,
        "new_confidence": new_conf,
    }


def log_feedback(
    args,
    vault: Path = VAULT,
    *,
    trust: str = "user",
    status_override: str | None = None,
    source: str = "cli_log_feedback",
    sync: bool = True,
) -> dict:
    """Registra resultado real em 08_Feedback/, recalibra pesos e (com --simulation) grava o exemplo rotulado."""
    today = date.today().isoformat()
    today_compact = today.replace("-", "")
    vault = Path(vault)
    nodes = load_graph(vault)
    by_stem = {n["stem"]: n for n in nodes}

    raw_neurons = getattr(args, "neurons", "") or ""
    requested = []
    for item in [x.strip() for x in raw_neurons.split(",") if x.strip()]:
        if item not in requested:
            requested.append(item)

    recalibrated = []
    missing = []
    no_recal = bool(getattr(args, "no_recalibrate", False))
    lr = float(getattr(args, "learning_rate", 0.05))
    if not math.isfinite(lr) or lr <= 0.0:
        raise ValueError(f"learning_rate inválido: {lr}. Esperado valor finito > 0.")

    for stem in requested:
        if stem in by_stem:
            if not no_recal:
                recalibrated.append(recalibrate_node(by_stem[stem]["path"], args.outcome, learning_rate=lr))
        else:
            missing.append(stem)

    # Exemplo rotulado para a Camada 2 (feature_vector + propensity herdados da simulação)
    sim_stem = (getattr(args, "simulation", None) or "").strip()
    sim_meta = None
    if sim_stem:
        sim_node = by_stem.get(sim_stem)
        if sim_node and sim_node["type"] == "simulacao":
            sim_meta = sim_node["meta"]
        else:
            missing.append(sim_stem)
            sim_stem = ""

    custom_slug = getattr(args, "slug", None)
    slug = sanitize_slug(custom_slug) if custom_slug else sanitize_slug(f"Feedback_{today_compact}_{args.company}_{args.outcome}")

    fb_dir = vault / "08_Feedback"
    fb_dir.mkdir(parents=True, exist_ok=True)
    p = fb_dir / f"{slug}.md"

    signal = OUTCOME_SIGNALS[args.outcome]
    fb_weight = round(clamp(signal / 1.5, -1.0, 1.0), 3)
    status = status_override if status_override else ("registrado" if no_recal else "aplicado")
    label = 1 if args.outcome in POSITIVE_OUTCOMES else 0

    if recalibrated:
        recal_lines = ["| Neurônio | Peso Anterior → Novo | Confiança Anterior → Nova |", "|---|---|---|"]
        for r in recalibrated:
            recal_lines.append(
                f"| [[{r['stem']}]] | `{r['old_weight']:+.3f}` → `{r['new_weight']:+.3f}` | `{int(round(r['old_confidence']*100))}%` → `{int(round(r['new_confidence']*100))}%` |"
            )
        recal_section = "\n".join(recal_lines)
    else:
        recal_section = "_Nenhuma recalibração aplicada neste registro._"

    missing_section = ""
    if missing:
        missing_section = "\n> **Aviso:** Neurônios não encontrados no cofre: " + ", ".join(f"`{m}`" for m in missing) + "\n"

    valid_links = [s for s in requested if s in by_stem]
    if "Campanha_Emprego" in by_stem and "Campanha_Emprego" not in valid_links:
        valid_links.append("Campanha_Emprego")
    links_md = "\n".join(f"- [[{lk}]]" for lk in valid_links) if valid_links else "_Nenhum nó conectado._"

    fields = {
        "type": "feedback",
        "layer": "feedback",
        "status": status,
        "outcome": args.outcome,
        "label": label,
        "weight": fb_weight,
        "confidence": 1.0,
    }
    lists = {}
    if sim_meta is not None:
        fields["simulation"] = f"[[{sim_stem}]]"
        p_sim = sim_meta.get("propensity", 1.0)
        fields["propensity"] = float(p_sim) if isinstance(p_sim, (int, float)) else 1.0
        fields["feature_schema"] = str(sim_meta.get("feature_schema", FEATURE_SCHEMA))
        fv = sim_meta.get("feature_vector")
        if isinstance(fv, list):
            lists["feature_vector"] = [float(v) for v in fv]
    fields["updated"] = today
    fields["trust"] = trust
    fields["source"] = source
    fields["valid_from"] = today
    fields["valid_to"] = ""
    fields["recorded_at"] = today
    fields["superseded_by"] = ""
    fields["derived"] = False
    fields["last_accessed"] = today
    lists["tags"] = ["feedback", args.outcome]

    typed = render_typed_links([("recalibrates", r["stem"]) for r in recalibrated])
    sim_line = f"\n- **Simulação de origem:** [[{sim_stem}]] (exemplo rotulado `label: {label}` para a Camada 2)" if sim_meta is not None else ""

    body = f"""{chr(10).join(frontmatter_lines(fields, lists))}
# Feedback — {args.company} · {args.title}

- **Resultado (`outcome`):** `{args.outcome}` (sinal `{signal:+.2f}`, taxa de aprendizado `{lr}`)
- **Motivo:** {args.reason}{sim_line}
{missing_section}
## Recalibração de Pesos
{recal_section}

## Neurônios Conectados
{links_md}

{typed}
"""
    write_note(p, body.strip() + "\n")
    if sync:
        sync_dashboard(load_graph(vault), vault=vault)

    return {
        "path": p,
        "slug": slug,
        "outcome": args.outcome,
        "recalibrated": recalibrated,
        "missing": missing,
        "label": label,
        "trust": trust,
        "status": status,
    }


# =============================================================================
# Camada semântica estilo GraphRAG — Sumários de Comunidade (MOCs sintetizados)
# =============================================================================

COMMUNITIES = (
    {
        "slug": "Funil_Vagas",
        "title": "Funil de Vagas",
        "about": "Triagem ATS, timing de candidatura, canais (indicação/InMail), vetos de agregadores e o loop evaluate-job → log-feedback.",
        "tags": {"campanha-emprego", "ats", "inhire", "timing", "referrals", "funil", "curriculo", "agregadores", "networking", "metricas"},
        "types": {"feedback", "simulacao"},
        "stems": {"Campanha_Emprego", "Disparo_Massa_Cego", "Zero_Match_Stack", "Bug_Mascara_Monetaria", "Inflacao_Titulos_Escopo"},
    },
    {
        "slug": "Entrevistas_STARR",
        "title": "Entrevistas & STARR",
        "about": "Preparação para entrevistas técnicas e comportamentais: live coding, histórias STARR, defesa de decisões e a vaga excepcional LEVTY.",
        "tags": {"entrevistas", "levty", "vaga-excepcional"},
        "types": set(),
        "stems": {"Historias_STARR", "Live_Coding_Metodo", "Defender_Decisoes_Era_IA", "Entrevistas_Carreira", "Vaga_Excepcional_LEVTY", "Referrals_Multiplicador_10x"},
    },
    {
        "slug": "Engenharia_Qualidade",
        "title": "Engenharia & Qualidade",
        "about": "Stack back-end real, portfólio verificável, testes automatizados, segurança anti-armadilha e ferramentas do próprio cérebro (Zaedro/Obsidian).",
        "tags": {"backend-java", "qa-ia", "engenharia", "portfolio", "seguranca", "obsidian", "zaedro", "perfil"},
        "types": set(),
        "stems": {"Stack_Nitida_E_Deploy", "Contexto_Joao_Vitor"},
    },
    {
        "slug": "Game_Dev_Kaedro",
        "title": "Game Dev / Kaedro",
        "about": "Domínio do irmão Kaedro (Godot 4.x / Game Dev) e do Project-Atakan, mantido fora do evaluate-job da campanha de emprego.",
        "tags": {"game-dev", "godot", "kaedro"},
        "types": set(),
        "stems": set(),
    },
)

_NON_MEMBER_TYPES = {"hub", "plano", "comunidade"}


def community_members(spec: dict, nodes: list[dict]) -> list[dict]:
    out = []
    for n in nodes:
        if n["type"] in _NON_MEMBER_TYPES:
            continue
        if n["stem"] in spec["stems"] or n["type"] in spec["types"] or set(n.get("tags", [])) & spec["tags"]:
            out.append(n)
    return out


def _render_community(spec: dict, members: list[dict], today: str) -> str:
    by_stem = {m["stem"]: m for m in members}
    counts: dict[str, int] = {}
    for m in members:
        counts[m["type"]] = counts.get(m["type"], 0) + 1
    positives = sorted((m for m in members if m["weight"] > 0 and m["type"] not in ("simulacao", "feedback")), key=lambda m: (-m["weight"] * m["confidence"], m["stem"]))
    vetos = sorted((m for m in members if m["weight"] < 0 and m["type"] == "restricao"), key=lambda m: (m["weight"], m["stem"]))
    mean_w = round(sum(m["weight"] for m in members) / len(members), 3)
    mean_c = round(sum(m["confidence"] for m in members) / len(members), 3)

    # Cadeias multi-hop tipadas (A -rel-> B -rel-> C) restritas à comunidade
    chains = []
    for a in sorted(members, key=lambda m: m["stem"]):
        if a["type"] not in ("evidencia", "projeto", "restricao"):
            continue
        for b_stem in a["links"]:
            b = by_stem.get(b_stem)
            r1 = relation_for(a["type"], b["type"]) if b else None
            if not r1:
                continue
            for c_stem in b["links"]:
                c = by_stem.get(c_stem)
                r2 = relation_for(b["type"], c["type"]) if c else None
                if r2 and c_stem != a["stem"] and c["type"] in ("decisao", "skill", "dominio"):
                    chains.append(f"- [[{a['stem']}]] —`{r1}`→ [[{b_stem}]] —`{r2}`→ [[{c_stem}]]")
    chains = chains[:12]

    rows = ["| Nó | Tipo | Peso | Confiança |", "|---|---|---:|---:|"]
    for m in sorted(members, key=lambda m: (m["type"], -abs(m["weight"]), m["stem"])):
        rows.append(f"| [[{m['stem']}]] | `{m['type']}` | `{m['weight']:+.2f}` | `{int(round(m['confidence'] * 100))}%` |")

    comp = " · ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
    top_pos = f"[[{positives[0]['stem']}]] (`{positives[0]['weight']:+.2f}` · `{int(round(positives[0]['confidence'] * 100))}%`)" if positives else "_nenhum_"
    top_veto = f"[[{vetos[0]['stem']}]] (`{vetos[0]['weight']:+.2f}`)" if vetos else "_nenhum_"
    fm = "\n".join(frontmatter_lines(
        {
            "type": "comunidade",
            "layer": "community",
            "status": "ativo",
            "weight": mean_w,
            "confidence": mean_c,
            "members": len(members),
            "updated": today,
            "trust": "verified",
            "source": "derived_sync",
            "valid_from": today,
            "valid_to": "",
            "recorded_at": today,
            "superseded_by": "",
            "derived": True,
            "last_accessed": today,
        },
        {"tags": ["comunidade", spec["slug"].lower().replace("_", "-")]},
    ))
    return f"""{fm}
# Comunidade — {spec['title']}

> Sumário de comunidade sintetizado automaticamente (GraphRAG leve) por `zaedro_brain.py sync-dashboard`. Não edite à mão.

{spec['about']}

## Síntese
- **Membros:** `{len(members)}` ({comp})
- **Peso médio:** `{mean_w:+.2f}` · **Confiança média:** `{int(round(mean_c * 100))}%`
- **Sinal excitatório mais forte:** {top_pos}
- **Veto mais forte:** {top_veto}

## Cadeias Multi-hop (Relações Tipadas)
{chr(10).join(chains) if chains else "_Nenhuma cadeia tipada de 2 saltos dentro desta comunidade._"}

## Membros
{chr(10).join(rows)}

## Consulta Dataview
```dataview
TABLE type, weight, confidence FROM outgoing([[]]) SORT weight DESC
```
"""


def build_community_summaries(nodes: list[dict], vault: Path = VAULT) -> list[Path]:
    """Escreve (somente se mudou) os MOCs de comunidade em 11_Comunidades/. Retorna os arquivos alterados."""
    vault = Path(vault)
    today = date.today().isoformat()
    changed = []
    for spec in COMMUNITIES:
        members = community_members(spec, nodes)
        if not members:
            continue
        p = vault / COMMUNITY_DIR / f"Comunidade_{spec['slug']}.md"
        text = _render_community(spec, members, today)
        if p.exists():
            old = p.read_text(encoding="utf-8").replace("\r\n", "\n")
            if re.sub(r"(?m)^updated: .*$", f"updated: {today}", old) == text:
                continue
        write_note(p, text)
        changed.append(p)
    return changed


# =============================================================================
# Dashboard + Canvas (auto-sync)
# =============================================================================

def regenerate_canvas(vault: Path = VAULT) -> dict | None:
    """Regenera o 00_Mapa_Neural_Zaedro.canvas. Falhas de validação viram aviso (a nota já foi salva)."""
    import build_canvas as bc  # import tardio: build_canvas importa este módulo

    try:
        stats = bc.build_canvas(Path(vault))
    except (AssertionError, OSError, ValueError) as exc:
        print(f"AVISO: Canvas não regenerado ({exc})", file=sys.stderr)
        return None
    print(f"OK: Canvas regenerado ({stats['cards']} cards, {stats['linked_files']} arquivos) em {stats['out_path']}")
    return stats


def _ml_dashboard_section(nodes: list[dict], existing: set[str]) -> str:
    st = model_status(nodes)
    vetos = " · ".join(f"[[{v}]]" if v in existing else f"`{v}`" for v in HARD_VETO_NEURONS)
    rep = st["report"]
    if rep:
        engine = f"`l2_platt` — {rep['estimator']} (backend `{rep['backend']}`)"
        brier_s = f"`{rep['brier_score_loss']:.4f}` (baseline `{rep['baseline_brier']:.4f}`)"
        ll_s = f"`{rep['log_loss']:.4f}` (baseline `{rep['baseline_log_loss']:.4f}`)"
        data = f"`{rep['n_samples']}` amostras (`{rep['n_positive']}` positivas) · CV externa `{rep['cv_folds']}` folds · IPW `1/propensity`"
    else:
        engine = f"`heuristic_ts` — pesos YAML + Thompson Sampling (ruído ∝ `1 - confidence`) · {st['reason']}"
        brier_s = f"`—` (aguardando ≥ {MIN_LABELED_FOR_ML} feedbacks rotulados)"
        ll_s = "`—`"
        data = f"`{st['labeled']}` feedbacks rotulados (`label` + `feature_vector`)"
    return f"""## 📈 Motor Decisório v2 (Híbrido · Regra 15 do Google)
| Componente | Estado |
|---|---|
| **Camada 1 — Hard Vetos determinísticos** | {vetos} |
| **Camada 2 — Score** | {engine} |
| **Calibração** | Platt Scaling (`method="{CALIBRATION_METHOD}"`) · isotônica e MLP proibidas |
| **Dados de treino** | {data} |
| `brier_score_loss` | {brier_s} |
| `log_loss` | {ll_s} |"""


def _inbox_dashboard_section(vault: Path, limit: int = 20) -> str:
    """Caixa de revisão (Fase 8): itens de `Inbox/` com `status: pendente`, gerados pelas rotinas para aprovação."""
    inbox = Path(vault) / "Inbox"
    pending: list[tuple[str, str]] = []
    if inbox.is_dir():
        for md in sorted(inbox.glob("*.md")):
            meta = parse_frontmatter(md.read_text(encoding="utf-8", errors="ignore"))
            if str(meta.get("status", "")) == "pendente":
                pending.append((md.stem, str(meta.get("origem", "?"))))
    if not pending:
        return "## 📥 Inbox — Pendências para Aprovação (0)\n_Nenhum item pendente. As rotinas autônomas colocam aqui tudo o que exige decisão humana._"
    lines = [f"## 📥 Inbox — Pendências para Aprovação ({len(pending)})", "| Item | Origem |", "|---|---|"]
    lines += [f"| [[{stem}]] | `{origem}` |" for stem, origem in pending[:limit]]
    if len(pending) > limit:
        lines.append(f"| … e mais {len(pending) - limit} itens em `Inbox/` | |")
    return "\n".join(lines)


def sync_dashboard(nodes: list[dict], vault: Path = VAULT, regenerate: bool = True) -> Path:
    vault = Path(vault)
    dashboard_path = vault / DASHBOARD_NAME
    if build_community_summaries(nodes, vault=vault):
        nodes = load_graph(vault)

    by_type = {}
    for n in nodes:
        by_type.setdefault(n["type"], []).append(n)
    existing = {n["stem"] for n in nodes}

    total_links = sum(len(n["links"]) for n in nodes)

    def make_table(items: list[dict]) -> str:
        if not items:
            return "_Nenhum nó nesta camada._"
        lines = ["| Nó | Status | Peso | Confiança | Conexões |", "|---|---|---:|---:|---:|"]
        for it in sorted(items, key=lambda x: (-abs(x["weight"]), x["stem"])):
            lines.append(
                f"| [[{it['stem']}]] | `{it['status']}` | `{it['weight']:+.2f}` | `{int(round(it['confidence']*100))}%` | {len(it['links'])} |"
            )
        return "\n".join(lines)

    hub_links = " · ".join(f"[[{n['stem']}]]" for n in by_type.get("dominio", []))
    plan_link = "[[00_Plano_Evolucao_Zaedro_Brain]]" if "00_Plano_Evolucao_Zaedro_Brain" in existing else "`00_Plano_Evolucao_Zaedro_Brain.md`"
    today = date.today().isoformat()

    content = f"""---
type: hub
layer: dashboard
status: ativo
updated: {today}
trust: verified
source: derived_sync
valid_from: {today}
valid_to: ""
recorded_at: {today}
superseded_by: ""
derived: true
last_accessed: {today}
tags:
  - hub
  - zaedro
---
# 00 — Dashboard Vivo do Zaedro (Rede de Decisão & Skills)

> **Cofre Local (Fora do Google Drive):** `{vault}`
> **Última sincronização:** `{today}` · **Nós ativos:** `{len(nodes)}` · **Sinapses (`[[links]]`):** `{total_links}` · **Plano:** {plan_link}

## Mapa Rápido de Camadas (Legenda do Graph View)
- 🟣 **Hub Central** (`#hub`) — este painel
- 🔵 **Domínios / Entrada** (`#dominio`): {hub_links}
- 🟢 **Skills Ativas** (`#skill`): capacidades operacionais em uso
- 🟡 **Aprendizados Validados** (`#aprendizado`): evidências empíricas com peso positivo
- 🟠 **Decisões / Regras** (`#decisao`): políticas ativas derivadas das evidências
- 🔴 **Restrições / Veto** (`#restricao`): neurônios inibitórios com peso negativo
- 🔷 **Evidências / Provas** (`#evidencia`): fontes primárias e métricas reais
- 🩷 **Feedback / Retroalimentação** (`#feedback`): resultados reais e recalibração de pesos
- 💠 **Projetos / Portfólio** (`#projeto`): evidência técnica real (Aura Clinic, AgroTracer, HealthWay)
- ⚪ **Simulações Avaliadas** (`#simulacao`): logs de decisões gerados por `evaluate-job`
- 🧩 **Comunidades** (`#comunidade`): sumários sintetizados por cluster (GraphRAG leve)

---

{_ml_dashboard_section(nodes, existing)}

---

{_inbox_dashboard_section(vault)}

---

## 🧩 Comunidades Sintetizadas ({len(by_type.get('comunidade', []))})
{make_table(by_type.get('comunidade', []))}

---

## 🟢 Skills Ativas no Momento ({len(by_type.get('skill', []))})
{make_table(by_type.get('skill', []))}

---

## 💠 Portfólio & Projetos Reais ({len(by_type.get('projeto', []))})
{make_table(by_type.get('projeto', []))}

---

## 🟡 Aprendizados Validados ({len(by_type.get('aprendizado', []))})
{make_table(by_type.get('aprendizado', []))}

---

## 🔷 Evidências & Fontes Primárias ({len(by_type.get('evidencia', []))})
{make_table(by_type.get('evidencia', []))}

---

## 🟠 Decisões & Regras Ativas ({len(by_type.get('decisao', []))})
{make_table(by_type.get('decisao', []))}

---

## 🔴 Restrições & Neurônios de Veto ({len(by_type.get('restricao', []))})
{make_table(by_type.get('restricao', []))}

---

## 🩷 Feedbacks & Retroalimentação ({len(by_type.get('feedback', []))})
{make_table(by_type.get('feedback', []))}

---

## ⚪ Simulações de Vagas Avaliadas ({len(by_type.get('simulacao', []))})
{make_table(by_type.get('simulacao', []))}

---

## ⚡ Como Executar o Motor Decisório (`zaedro_brain.py`)
```powershell
# Atualizar este dashboard, as comunidades e o Canvas após criar/editar nós:
python 06_Motor_Decisao/zaedro_brain.py sync-dashboard

# Avaliar uma vaga, salvar a simulação (propensity + feature_vector) e gerar o Canvas focal explicado:
python 06_Motor_Decisao/zaedro_brain.py evaluate-job --company "LEVTY" --title "Dev Trainee" --match 92 --seniority trainee --hours 12 --local-uberlandia --projects "Projeto_Aura_Clinic,Projeto_AgroTracer" --explain-graph

# Registrar feedback real (log-feedback), recalibrar pesos e gravar o exemplo rotulado da simulação:
python 06_Motor_Decisao/zaedro_brain.py log-feedback --company "LEVTY" --title "Trainee Tech 2027" --outcome entrevista --reason "Convite para etapa técnica presencial" --neurons "Timing_Primeiras_24h,Stack_Nitida_E_Deploy,Projeto_AgroTracer" --simulation "Sim_20261218_LEVTY_Trainee_Tech_2027"

# Higiene: recalcular Relações Tipadas e validar o YAML plano de todo o cofre:
python 06_Motor_Decisao/zaedro_brain.py migrate-vault
```
"""
    atomic_write_text(dashboard_path, content.strip() + "\n")
    print(f"OK: Dashboard sincronizado ({len(nodes)} nos, {total_links} conexoes) em {dashboard_path}")
    if regenerate:
        regenerate_canvas(vault)
    return dashboard_path


def log_decision(
    args,
    vault: Path = VAULT,
    *,
    trust: str = "user",
    source: str = "cli_log_decision",
    sync: bool = True,
) -> Path:
    vault = Path(vault)
    slug = sanitize_slug(args.slug)
    dec_dir = vault / "04_Decisoes"
    dec_dir.mkdir(parents=True, exist_ok=True)
    p = dec_dir / f"{slug}.md"
    links_md = "\n".join(f"- [[{lk.strip()}]]" for lk in args.links.split(",") if lk.strip())
    fm = "\n".join(frontmatter_lines(
        {
            "type": "decisao",
            "layer": "output",
            "status": args.status,
            "weight": float(args.weight),
            "confidence": float(args.confidence),
            "updated": date.today().isoformat(),
            "trust": trust,
            "source": source,
            "valid_from": date.today().isoformat(),
            "valid_to": "",
            "recorded_at": date.today().isoformat(),
            "superseded_by": "",
            "derived": False,
            "last_accessed": date.today().isoformat(),
        },
        {"tags": ["decisao"]},
    ))
    body = f"""{fm}
# Decisão — {args.title}

{args.reason}

## Conectada a
{links_md}
"""
    type_by_stem = {n["stem"]: n["type"] for n in load_graph(vault)}
    write_note(p, apply_typed_links(body.strip() + "\n", type_by_stem))
    if sync:
        print(f"OK: Decisao salva em {p}")
        sync_dashboard(load_graph(vault), vault=vault)
    return p


def migrate_vault(vault: Path = VAULT) -> dict:
    """Recalcula Relações Tipadas, preenche campos de frontmatter da Fase 4 (idempotente) e audita YAML plano."""
    vault = Path(vault)
    today = date.today().isoformat()
    nodes = load_graph(vault)
    type_by_stem = {n["stem"]: n["type"] for n in nodes}
    updated, metadata_updated, violations = [], [], {}
    for n in nodes:
        text = n["path"].read_text(encoding="utf-8")
        new_text = text
        if n["type"] not in ("simulacao", "comunidade", "plano", "hub", "persona"):
            typed_text = apply_typed_links(new_text, type_by_stem)
            if typed_text != new_text:
                updated.append(n["rel"])
                new_text = typed_text
        meta_text = ensure_phase4_frontmatter(new_text, today=today)
        if meta_text != new_text:
            metadata_updated.append(n["rel"])
            new_text = meta_text
        if new_text != text:
            atomic_write_text(n["path"], new_text)
    for md in iter_markdown(vault):
        if is_hidden(md, vault):
            continue
        errs = validate_flat_frontmatter(md.read_text(encoding="utf-8"))
        if errs:
            violations[str(md.relative_to(vault))] = errs
    sync_dashboard(load_graph(vault), vault=vault)
    return {
        "typed_links_updated": updated,
        "metadata_updated": metadata_updated,
        "yaml_violations": violations,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Zaedro Brain v2 — Obsidian Decision Graph Engine")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sync-dashboard", help="Sincroniza Dashboard, Comunidades e Canvas com todos os nos do cofre")
    sub.add_parser("migrate-vault", help="Recalcula Relacoes Tipadas e valida o YAML plano de todo o cofre")

    ev = sub.add_parser("evaluate-job", help="Avalia uma vaga (vetos + score v2) e salva simulacao em 10_Simulacoes/")
    ev.add_argument("--company", required=True)
    ev.add_argument("--title", required=True)
    ev.add_argument("--match", type=float, required=True, help="Aderencia tecnica 0-100")
    ev.add_argument("--seniority", choices=["estagio", "trainee", "junior", "pleno", "senior", "lead", "staff"], required=True)
    ev.add_argument("--hours", type=float, default=24.0, help="Horas desde a publicacao")
    ev.add_argument("--referral", action="store_true")
    ev.add_argument("--aggregator", action="store_true")
    ev.add_argument("--local-uberlandia", action="store_true")
    ev.add_argument("--english-fluent-required", action="store_true")
    ev.add_argument("--prompt-injection", action="store_true", help="Processo com armadilha de prompt injection / texto oculto (Hard Veto)")
    ev.add_argument("--projects", default="", help="Projetos de portfolio alinhados (separados por virgula)")
    ev.add_argument("--slug", default=None, help="Slug opcional para o arquivo em 10_Simulacoes/")
    ev.add_argument("--ts-seed", type=int, default=None, help="Semente do Thompson Sampling (padrao: hash dos parametros)")
    ev.add_argument("--no-save", action="store_true", help="Executa sem salvar no Markdown em 10_Simulacoes/")
    ev.add_argument("--explain-graph", action="store_true", help="Gera 10_Simulacoes/Sim_Explicada_<slug>.canvas com os neuronios disparados")

    ld = sub.add_parser("log-decision", help="Cria um novo no de decisao no cofre e sincroniza o dashboard")
    ld.add_argument("--slug", required=True)
    ld.add_argument("--title", required=True)
    ld.add_argument("--reason", required=True)
    ld.add_argument("--links", default="Campanha_Emprego")
    ld.add_argument("--status", default="aceita")
    ld.add_argument("--weight", type=float, default=0.85)
    ld.add_argument("--confidence", type=float, default=0.90)

    fb = sub.add_parser("log-feedback", help="Registra resultado real em 08_Feedback/ e recalibra pesos dos neuronios conectados")
    fb.add_argument("--company", required=True)
    fb.add_argument("--title", required=True)
    fb.add_argument("--outcome", choices=list(OUTCOME_SIGNALS.keys()), required=True)
    fb.add_argument("--reason", required=True)
    fb.add_argument("--neurons", default="", help="Stems dos neuronios influenciadores separados por virgula")
    fb.add_argument("--simulation", default=None, help="Stem da simulacao de origem (copia feature_vector/propensity -> exemplo rotulado)")
    fb.add_argument("--learning-rate", type=float, default=0.05)
    fb.add_argument("--slug", default=None)
    fb.add_argument("--no-recalibrate", action="store_true", help="Apenas registra o feedback sem alterar pesos")

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = resolve_vault(args.vault)
    nodes = load_graph(vault)

    if args.cmd == "sync-dashboard":
        sync_dashboard(nodes, vault=vault)
    elif args.cmd == "migrate-vault":
        res = migrate_vault(vault)
        print(f"OK: Relacoes Tipadas atualizadas em {len(res['typed_links_updated'])} notas")
        if res["yaml_violations"]:
            print("VIOLACOES DE YAML PLANO:")
            for rel, errs in res["yaml_violations"].items():
                print(f"  {rel}: {errs}")
            return 1
    elif args.cmd == "evaluate-job":
        res = evaluate_job(args, nodes)
        print(f"=== AVALIACAO ZAEDRO BRAIN v2: {res['company']} — {res['title']} ===")
        print(f"VEREDITO: {res['verdict']} | SCORE: {res['score']}% | MOTOR: {res['engine']} | PROPENSAO: {res['propensity']}")
        if res["veto_reasons"]:
            print("VETOS ATIVADOS (Camada 1):", "; ".join(res["veto_reasons"]))
        print("NEURONIOS ATIVADOS:")
        for name, val, desc in res["signals"]:
            print(f"  [{val:+.3f}] {name}: {desc}")
        if res.get("ignored_projects"):
            print("  AVISO (projetos ignorados/invalidos):", ", ".join(res["ignored_projects"]))
        sim_path = None
        if not args.no_save:
            sim_path = save_simulation(res, args, vault=vault)
            print(f"OK: Simulacao salva em {sim_path}")
            sync_dashboard(load_graph(vault), vault=vault)
        if args.explain_graph:
            import build_canvas as bc

            out = bc.build_explain_canvas(res, vault, simulation_slug(res, args), sim_path=sim_path)
            print(f"OK: Canvas focal explicado salvo em {out}")
    elif args.cmd == "log-decision":
        log_decision(args, vault=vault)
    elif args.cmd == "log-feedback":
        fb_res = log_feedback(args, vault=vault)
        print(f"OK: Feedback salvo em {fb_res['path']} (outcome={fb_res['outcome']}, label={fb_res['label']})")
        for r in fb_res["recalibrated"]:
            print(
                f"  RECALIBRADO {r['stem']}: weight {r['old_weight']:+.3f} -> {r['new_weight']:+.3f} | "
                f"confidence {r['old_confidence']:.3f} -> {r['new_confidence']:.3f}"
            )
        if fb_res["missing"]:
            print("  AVISO (nao encontrados):", ", ".join(fb_res["missing"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
