"""Gera o Obsidian Canvas visual e legível (00_Mapa_Neural_Zaedro.canvas) espelhando as 10 camadas do cofre."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import zaedro_brain as zb
from vault_io import atomic_write_text, is_hidden, iter_markdown, resolve_vault  # noqa: F401 (is_hidden reexportado)

DEFAULT_VAULT = resolve_vault()
CANVAS_FILENAME = "00_Mapa_Neural_Zaedro.canvas"

# Cores alinhadas 1:1 com .obsidian/graph.json (JSON Canvas 1.0 hex colors)
COLORS = {
    "hub": "#a855f7",
    "dominio": "#3b7ff6",
    "projeto": "#6366f1",
    "skill": "#22c55e",
    "evidencia": "#06b6d4",
    "aprendizado": "#eab308",
    "restricao": "#ef4444",
    "decisao": "#f97316",
    "simulacao": "#94a3b8",
    "feedback": "#ec4899",
    "comunidade": "#14b8a6",
}

H1_PREFIX_RE = re.compile(
    r"^(?:Domínio|Skill|Aprendizado|Decisão|Restrição(?:\s*\(VETO\))?|Evidência|Feedback|Projeto|Simulação|Comunidade|Plano)\s*[—–-]\s*",
    re.IGNORECASE,
)


def _short_label(h1: str, fallback: str, max_len: int = 42) -> str:
    clean = H1_PREFIX_RE.sub("", h1.strip())
    clean = (
        clean.replace("|", "·")
        .replace("[", "(")
        .replace("]", ")")
        .replace("\\", "/")
        .strip()
    )
    if not clean:
        clean = fallback.replace("_", " ")
    if len(clean) <= max_len:
        return clean

    trail = " ,;:-–—/+&·.("
    cut = clean[: max_len - 1].rsplit(" ", 1)[0].rstrip(trail)
    if len(cut) < 12:
        cut = clean[: max_len - 1].rstrip(trail)

    # Nunca deixar parêntese aberto sem fechar (ex.: "AgroTracer (Python /…")
    if cut.count("(") > cut.count(")"):
        last_open = cut.rfind("(")
        prefix = cut[:last_open].rstrip(trail)
        if len(prefix) >= 16:
            return prefix + "…"
        inner = cut[: max_len - 2].rsplit(" ", 1)[0].rstrip(trail)
        if len(inner) > last_open + 1:
            return inner + "…)"
        return prefix + "…" if prefix else cut + "…"

    return cut + "…"


def _fmt_weight(w: Any) -> str:
    if isinstance(w, (int, float)):
        return f"{w:+.2f}"
    return "—"


def _fmt_conf(c: Any) -> str:
    if isinstance(c, (int, float)):
        return f"{int(round(c * 100))}%"
    return "—"


def _load_folder_items(vault: Path, folder: str, inhibitory: bool = False) -> list[dict[str, Any]]:
    p = vault / folder
    if not p.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for md in sorted(p.glob("*.md")):
        text = md.read_text(encoding="utf-8")
        meta = zb.parse_frontmatter(text)
        h1 = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), md.stem)
        links = [t for t in re.findall(r"\[\[([^\]|#]+)", text) if t != "links"]
        items.append({
            "stem": md.stem,
            "path": md,
            "h1": h1,
            "label": _short_label(h1, md.stem),
            "meta": meta,
            "weight": meta.get("weight"),
            "confidence": meta.get("confidence"),
            "status": str(meta.get("status", "—")),
            "verdict": str(meta.get("verdict", "")),
            "score": meta.get("score"),
            "links": links,
        })

    def _sort_key(item: dict[str, Any]) -> tuple[float, str]:
        w = item["weight"]
        val = float(w) if isinstance(w, (int, float)) else 0.0
        return (val if inhibitory else -val, item["stem"])

    items.sort(key=_sort_key)
    return items


def _render_node_table(
    title: str,
    subtitle: str,
    items: list[dict[str, Any]],
    show_conf: bool = True,
) -> tuple[str, int]:
    lines = [f"### {title} ({len(items)})", "", f"*{subtitle}*", ""]
    if not items:
        lines.append("_Nenhum nó nesta camada ainda._")
        return "\n".join(lines), 170

    if show_conf:
        lines.append("| Nó | Peso | Conf. |")
        lines.append("|---|---:|---:|")
        for it in items:
            # Em tabelas Markdown do Obsidian, o pipe de alias PRECISA ser escapado como \|
            link = f"[[{it['stem']}\\|{it['label']}]]"
            lines.append(f"| {link} | `{_fmt_weight(it['weight'])}` | `{_fmt_conf(it['confidence'])}` |")
    else:
        lines.append("| Nó | Peso | Status |")
        lines.append("|---|---:|---|")
        for it in items:
            link = f"[[{it['stem']}\\|{it['label']}]]"
            lines.append(f"| {link} | `{_fmt_weight(it['weight'])}` | `{it['status']}` |")

    # Altura generosa para garantir zero scrollbars no Obsidian (fonte 16px+ sem quebra de célula)
    height = 160 + len(items) * 40 + 24
    return "\n".join(lines), height


def _render_simulation_card(
    sim: dict[str, Any],
    label_by_stem: dict[str, str],
) -> tuple[str, str, int]:
    verdict = sim["verdict"].upper() or sim["status"].upper()
    score = sim["score"]
    score_str = f"{score:.1f}%" if isinstance(score, (int, float)) else "—"
    if "APROV" in verdict:
        badge, color = "🟢 APROVAR", COLORS["skill"]
    elif "VET" in verdict:
        badge, color = "🔴 VETAR", COLORS["restricao"]
    else:
        badge, color = "🟡 REVISAR", COLORS["aprendizado"]

    # Extrai neurônios válidos citados na simulação (evitando duplicatas e links quebrados)
    seen: set[str] = set()
    fired_lines: list[str] = []
    for lk in sim["links"]:
        if lk not in seen and lk != "Campanha_Emprego" and lk in label_by_stem:
            seen.add(lk)
            disp = label_by_stem[lk]
            fired_lines.append(f"- [[{lk}|{disp}]]")
        if len(fired_lines) >= 4:
            break

    fired_block = "\n".join(fired_lines) if fired_lines else "_Sem neurônios extras_"
    text = (
        f"### {badge} · `{score_str}`\n\n"
        f"**Vaga:** [[{sim['stem']}|{sim['label']}]]\n\n"
        f"**Principais neurônios disparados:**\n"
        f"{fired_block}"
    )
    return text, color, 295


def _validate_canvas(
    vault: Path,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    group_children: dict[str, list[str]],
) -> dict[str, Any]:
    by_id = {n["id"]: n for n in nodes}
    assert len(by_id) == len(nodes), "IDs de nós duplicados no Canvas"

    for e in edges:
        assert e["fromNode"] in by_id and e["toNode"] in by_id, f"Edge inválida: {e}"

    def _overlaps(a: dict[str, Any], b: dict[str, Any]) -> bool:
        return not (
            a["x"] + a["width"] <= b["x"]
            or b["x"] + b["width"] <= a["x"]
            or a["y"] + a["height"] <= b["y"]
            or b["y"] + b["height"] <= a["y"]
        )

    groups = [n for n in nodes if n["type"] == "group"]
    cards = [n for n in nodes if n["type"] != "group"]

    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            assert not _overlaps(groups[i], groups[j]), (
                f"Grupos sobrepostos: {groups[i]['id']} e {groups[j]['id']}"
            )

    for i in range(len(cards)):
        for j in range(i + 1, len(cards)):
            assert not _overlaps(cards[i], cards[j]), (
                f"Cards sobrepostos: {cards[i]['id']} e {cards[j]['id']}"
            )

    for gid, child_ids in group_children.items():
        g = by_id[gid]
        for cid in child_ids:
            c = by_id[cid]
            assert (
                c["x"] >= g["x"]
                and c["y"] >= g["y"]
                and c["x"] + c["width"] <= g["x"] + g["width"]
                and c["y"] + c["height"] <= g["y"] + g["height"]
            ), f"Card {cid} extrapola grupo {gid}"

    # Verifica wikilinks e integridade de tabelas Markdown em todos os text cards
    all_mds = iter_markdown(vault)
    real_stems = {p.stem for p in all_mds}
    linked_stems: set[str] = set()
    broken_links: list[tuple[str, str]] = []
    for c in cards:
        if c["type"] == "text":
            for target in re.findall(r"\[\[([^\]|\\#]+)", c["text"]):
                if target in real_stems:
                    linked_stems.add(target)
                else:
                    broken_links.append((c["id"], target))

            # Em tabelas Markdown do Obsidian, pipes não escapados dentro de [[...]] quebram colunas
            expected_cols: int | None = None
            for line in c["text"].splitlines():
                stripped = line.strip()
                if stripped.startswith("|") and stripped.endswith("|"):
                    unescaped_pipes = len(re.findall(r"(?<!\\)\|", stripped))
                    cols = unescaped_pipes - 1
                    if expected_cols is None:
                        expected_cols = cols
                    else:
                        assert cols == expected_cols, (
                            f"Tabela quebrada em {c['id']} (esperado {expected_cols} colunas, "
                            f"encontrado {cols}): {stripped}"
                        )
                else:
                    expected_cols = None

    assert broken_links == [], f"Wikilinks quebrados no Canvas: {broken_links}"
    missing = sorted(real_stems - linked_stems)
    assert missing == [], f"Arquivos do cofre não espelhados no Canvas: {missing}"

    return {
        "nodes": len(nodes),
        "groups": len(groups),
        "cards": len(cards),
        "edges": len(edges),
        "linked_files": len(linked_stems),
    }


def build_canvas(vault: Path = DEFAULT_VAULT, out_path: Path | None = None) -> dict[str, Any]:
    vault = Path(vault)
    target_path = Path(out_path) if out_path else (vault / CANVAS_FILENAME)

    dominios = _load_folder_items(vault, "01_Dominios")
    skills = _load_folder_items(vault, "02_Skills")
    aprendizados = _load_folder_items(vault, "03_Aprendizados")
    decisoes = _load_folder_items(vault, "04_Decisoes")
    restricoes = _load_folder_items(vault, "05_Restricoes", inhibitory=True)
    evidencias = _load_folder_items(vault, "07_Evidencias")
    feedbacks = _load_folder_items(vault, "08_Feedback")
    projetos = _load_folder_items(vault, "09_Projetos")
    simulacoes = _load_folder_items(vault, "10_Simulacoes")
    comunidades = _load_folder_items(vault, zb.COMMUNITY_DIR)

    total_layer_nodes = (
        len(dominios)
        + len(skills)
        + len(aprendizados)
        + len(decisoes)
        + len(restricoes)
        + len(evidencias)
        + len(feedbacks)
        + len(projetos)
        + len(simulacoes)
        + len(comunidades)
    )

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    group_children: dict[str, list[str]] = {}

    def add_group(gid: str, label: str, x: int, y: int, w: int, h: int, color: str) -> None:
        nodes.append({
            "id": gid,
            "type": "group",
            "label": label,
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "color": color,
        })
        group_children[gid] = []

    def add_card(
        cid: str,
        text: str,
        x: int,
        y: int,
        w: int,
        h: int,
        color: str,
        parent_group: str | None = None,
    ) -> None:
        nodes.append({
            "id": cid,
            "type": "text",
            "text": text,
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "color": color,
        })
        if parent_group is not None:
            group_children[parent_group].append(cid)

    # =========================================================================
    # BAND 0 — CABEÇALHO & FÓRMULA (Largura total = 3540px, y = 0, h = 260px)
    # =========================================================================
    col_w = 600
    col_gap = 135
    total_w = 5 * col_w + 4 * col_gap  # 3540px
    band0_h = 260

    has_dashboard = (vault / "00_Dashboard_Zaedro.md").exists()
    dash_link = (
        "[[00_Dashboard_Zaedro|00 — Dashboard Vivo do Zaedro]]"
        if has_dashboard
        else "`00_Dashboard_Zaedro.md`"
    )
    has_plan = (vault / "00_Plano_Evolucao_Zaedro_Brain.md").exists()
    plan_link = (
        " · **Plano v2:** [[00_Plano_Evolucao_Zaedro_Brain|Plano de Evolução]]"
        if has_plan
        else ""
    )
    has_persona = (vault / "persona" / "core.md").exists()
    persona_link = (
        " · **Persona:** [[core|Persona Zaedro]]"
        if has_persona
        else ""
    )

    header_text = (
        "# 🧠 ZAEDRO BRAIN — Arquitetura Visual da Rede de Decisão\n\n"
        f"**Fluxo da esquerda para a direita** espelhando **{total_layer_nodes} nós reais em 10 camadas** "
        "(com as mesmas cores do **Graph View**):\n\n"
        "🔵 **1. Entrada** (Domínios + Portfólio) ➜ "
        "🟢 **2. Skills Ativas** ➜ "
        "🟡 **3. Sinais Positivos (+)** ➜ "
        "🔴 **4. Vetos (-)** ➜ "
        "🟠 **5. Decisões & Motor** ➜ "
        "⚪ **6. Simulações** ➜ "
        "🩷 **7. Feedback**\n\n"
        f"💡 *Clique em qualquer link azul (ou passe o mouse com Ctrl) para abrir a nota real.* · "
        f"**Painel Completo:** {dash_link}{plan_link}{persona_link}"
    )
    header_w = 2300
    add_card("card_header", header_text, x=0, y=0, w=header_w, h=band0_h, color=COLORS["hub"])

    formula_text = (
        "## 📐 Como o Motor v2 Decide (`zaedro_brain.py`)\n\n"
        "**Camada 1:** Hard Vetos determinísticos · **Camada 2:** `sigmoid(bias + Σ peso × confiança)` "
        "+ Thompson Sampling (< 30 feedbacks) ou **LR L2 + Platt** (≥ 30)\n\n"
        "- 🟢 **APROVAR** — score amostrado `≥ 65%` e zero vetos\n"
        "- 🟡 **REVISAR** — score amostrado `< 65%` (análise manual)\n"
        "- 🔴 **VETAR** — **qualquer Hard Veto disparado** (score limitado a `15%`)"
    )
    formula_x = header_w + col_gap
    add_card("card_formula", formula_text, x=formula_x, y=0, w=total_w - formula_x, h=band0_h, color=COLORS["hub"])

    edges.append({
        "id": "edge_header_formula",
        "fromNode": "card_header",
        "fromSide": "right",
        "toNode": "card_formula",
        "toSide": "left",
        "color": COLORS["hub"],
        "label": "Fórmula",
    })

    # =========================================================================
    # BAND 1 — 5 COLUNAS ALINHADAS (y = 340)
    # =========================================================================
    band1_y = band0_h + 90  # 340
    pad_x = 28
    pad_top = 56
    pad_bottom = 28
    card_gap = 24
    inner_w = col_w - 2 * pad_x  # 484px

    # Prepara o conteúdo e altura natural de cada coluna
    dom_txt, dom_h = _render_node_table(
        "🔵 Domínios de Atuação",
        "Define o contexto do problema atual",
        dominios,
    )
    proj_txt, proj_h = _render_node_table(
        "💠 Portfólio Real (Provas)",
        "Evidência técnica que eleva o score na triagem",
        projetos,
    )
    entrada_info_txt = (
        "### 🧭 Como um Caso Entra na Rede\n\n"
        "1. O problema entra por um **Domínio** (ex.: vaga, entrevista ou código).\n"
        "2. Projetos reais do **Portfólio** injetam prova concreta (`+peso`) em vez de texto genérico.\n"
        "3. O contexto ativa automaticamente as **Skills** da Camada 2."
    )
    entrada_info_h = 225

    skills_txt, skills_h = _render_node_table(
        "🟢 Skills Operacionais",
        "Playbooks carregados pelo Zaedro por cenário",
        skills,
    )
    skills_info_txt = (
        "### ⚡ Roteamento por Missão\n\n"
        "- **Vagas & CV:** ativa triagem ATS, janela ≤25h e regras salariais.\n"
        "- **Segurança:** bloqueia prompt injection e armadilhas ocultas.\n"
        "- **Código & Git:** mantém diffs cirúrgicos e zero regressões.\n"
        "- **Perfil:** preserva stack real (Java 17, Spring Boot 3, Python, SQL)."
    )
    skills_info_h = 245

    evid_txt, evid_h = _render_node_table(
        "🔷 Evidências & Fontes Primárias",
        "Dados reais que sustentam os pesos positivos",
        evidencias,
    )
    apren_txt, apren_h = _render_node_table(
        "🟡 Aprendizados Validados",
        "Neurônios excitatórios (weight > 0)",
        aprendizados,
    )

    rest_txt, rest_h = _render_node_table(
        "🔴 Restrições / Neurônios de Veto",
        "Neurônios inibitórios (weight < 0)",
        restricoes,
    )
    hard_veto_txt = (
        "### 🛡️ Camada 1 — Hard Vetos (Bloqueio Imediato)\n\n"
        "Determinísticos e **separados do modelo** (Regra 15 do Google). Qualquer um ➜ **🔴 VETAR**:\n\n"
        "1. **Agregador proibido** (Jobgether, Lensa, TieTalent, Remote Hunter)\n"
        "2. **Match técnico < 75%** ou **inglês fluente eliminatório** (Zero-Match)\n"
        "3. **Senioridade Sênior/Lead/Staff** (Regra 80/20)\n"
        "4. **Prompt injection / texto oculto** no processo"
    )
    hard_veto_h = 300

    dec_txt, dec_h = _render_node_table(
        "🟠 Políticas & Decisões Ativas",
        "Regras operacionais derivadas das evidências",
        decisoes,
        show_conf=False,
    )
    motor_txt = (
        "### ⚙️ Motor Decisório (`06_Motor_Decisao`)\n\n"
        "- `evaluate-job` — vetos + score v2, salva `propensity` e `feature_vector`\n"
        "- `--explain-graph` — Canvas focal `Sim_Explicada_<vaga>.canvas`\n"
        "- `log-feedback` — **recalibra pesos YAML** e grava exemplo rotulado\n"
        "- `sync-dashboard` — Dashboard, Comunidades e este Canvas\n\n"
        "💡 *Este Canvas é regenerado automaticamente por esses comandos.*"
    )
    motor_h = 280

    col_specs = [
        {
            "id": "grp_entrada",
            "label": "CAMADA 1 — Entrada (Domínios & Portfólio)",
            "color": COLORS["dominio"],
            "cards": [
                ("card_dominios", dom_txt, dom_h, COLORS["dominio"]),
                ("card_projetos", proj_txt, proj_h, COLORS["projeto"]),
                ("card_entrada_info", entrada_info_txt, entrada_info_h, COLORS["dominio"]),
            ],
        },
        {
            "id": "grp_skills",
            "label": "CAMADA 2 — Skills Ativas",
            "color": COLORS["skill"],
            "cards": [
                ("card_skills", skills_txt, skills_h, COLORS["skill"]),
                ("card_skills_info", skills_info_txt, skills_info_h, COLORS["skill"]),
            ],
        },
        {
            "id": "grp_positivos",
            "label": "CAMADA 3 — Sinais Positivos (+)",
            "color": COLORS["aprendizado"],
            "cards": [
                ("card_evidencias", evid_txt, evid_h, COLORS["evidencia"]),
                ("card_aprendizados", apren_txt, apren_h, COLORS["aprendizado"]),
            ],
        },
        {
            "id": "grp_vetos",
            "label": "CAMADA 4 — Neurônios de Veto (-)",
            "color": COLORS["restricao"],
            "cards": [
                ("card_restricoes", rest_txt, rest_h, COLORS["restricao"]),
                ("card_hard_vetos", hard_veto_txt, hard_veto_h, COLORS["restricao"]),
            ],
        },
        {
            "id": "grp_decisoes",
            "label": "CAMADA 5 — Decisões & Motor",
            "color": COLORS["decisao"],
            "cards": [
                ("card_decisoes", dec_txt, dec_h, COLORS["decisao"]),
                ("card_motor_cli", motor_txt, motor_h, COLORS["decisao"]),
            ],
        },
    ]

    # Calcula altura uniforme para todas as 5 colunas da Band 1
    def _col_needed_h(spec: dict[str, Any]) -> int:
        c_list = spec["cards"]
        return pad_top + sum(c[2] for c in c_list) + card_gap * (len(c_list) - 1) + pad_bottom

    band1_h = max(_col_needed_h(s) for s in col_specs)

    edge_labels_band1 = {
        1: "Ativa Skills",
        2: "Pesos (+)",
        3: "Filtra (-)",
        4: "Sigmoide",
    }

    for idx, spec in enumerate(col_specs):
        gx = idx * (col_w + col_gap)
        add_group(spec["id"], spec["label"], gx, band1_y, col_w, band1_h, spec["color"])

        cur_y = band1_y + pad_top
        cards_in_col = spec["cards"]
        for c_idx, (cid, ctext, ch, ccolor) in enumerate(cards_in_col):
            # Limita o esticamento do último card a +64px para evitar grandes vazios em branco
            if c_idx == len(cards_in_col) - 1:
                avail_h = (band1_y + band1_h - pad_bottom) - cur_y
                render_h = min(avail_h, ch + 64)
            else:
                render_h = ch
            add_card(cid, ctext, gx + pad_x, cur_y, inner_w, render_h, ccolor, parent_group=spec["id"])
            cur_y += render_h + card_gap

        if idx > 0:
            prev_id = col_specs[idx - 1]["id"]
            edges.append({
                "id": f"edge_{prev_id}_{spec['id']}",
                "fromNode": prev_id,
                "fromSide": "right",
                "toNode": spec["id"],
                "toSide": "left",
                "color": spec["color"],
                "label": edge_labels_band1[idx],
            })

    # =========================================================================
    # BAND 2 — LEGENDA + RETROALIMENTAÇÃO + SIMULAÇÕES (Alinhada em 0..3540px)
    # =========================================================================
    band2_y = band1_y + band1_h + 150

    # Coluna esquerda (x = 0, w = 540): Legenda do Graph View
    legenda_txt = (
        "### 🎨 Legenda das 10 Camadas\n\n"
        "- 🟣 **Hub / Dashboard** (`#hub`)\n"
        "- 🔵 **Domínios** (`#dominio`) · 💠 **Projetos** (`#projeto`)\n"
        "- 🟢 **Skills Ativas** (`#skill`)\n"
        "- 🔷 **Evidências** (`#evidencia`) · 🟡 **Aprendizados** (`#aprendizado`)\n"
        "- 🔴 **Restrições / Veto** (`#restricao`)\n"
        "- 🟠 **Decisões / Regras** (`#decisao`)\n"
        "- ⚪ **Simulações** (`#simulacao`) · 🩷 **Feedback** (`#feedback`)\n"
        "- 🧩 **Comunidades** (`#comunidade`)"
    )
    legenda_h = 305

    # Grupo central (x = 615, w = 1155): Retroalimentação (08_Feedback)
    fb_x = col_w + col_gap  # 615
    fb_w = 2 * col_w + col_gap  # 1155
    fb_table_txt, fb_table_h = _render_node_table(
        "🩷 Feedbacks Reais Registrados",
        "Resultados reais de candidaturas",
        feedbacks,
        show_conf=False,
    )
    fb_loop_txt = (
        "### 🔄 Como o Loop Recalibra a Rede\n\n"
        "- **Entrevista / Oferta:** aumenta `weight` e `confidence` dos neurônios positivos ativados.\n"
        "- **Recusa / Sem resposta:** reduz pesos positivos e reforça neurônios de veto.\n"
        "- **Efeito imediato:** o próximo `evaluate-job` já lê os pesos novos no YAML."
    )
    fb_card_h = max(fb_table_h, 245)

    # Grupo direito (x = 1845, w = 1155): Simulações Reais (10_Simulacoes)
    sim_x = 3 * (col_w + col_gap)  # 1845
    sim_w = 2 * col_w + col_gap  # 1155

    label_by_stem = {
        it["stem"]: it["label"]
        for bucket in (dominios, skills, aprendizados, decisoes, restricoes, evidencias, feedbacks, projetos, simulacoes, comunidades)
        for it in bucket
    }

    sim_cards_data: list[tuple[str, str, str, int]] = []
    if len(simulacoes) <= 2:
        for s in simulacoes:
            stxt, scol, sh = _render_simulation_card(s, label_by_stem)
            sim_cards_data.append((f"card_sim_{s['stem']}", stxt, scol, sh))
        sim_inner_h = max((c[3] for c in sim_cards_data), default=220)
    else:
        # Se o usuário acumular 3+ simulações, usa tabela limpa para nunca sobrepor
        stxt, sh = _render_node_table(
            "⚪ Simulações Avaliadas",
            "Histórico gerado por evaluate-job",
            simulacoes,
            show_conf=False,
        )
        sim_cards_data.append(("card_sims_table", stxt, COLORS["simulacao"], sh))
        sim_inner_h = sh

    com_txt, com_h = _render_node_table(
        "🧩 Comunidades (GraphRAG leve)",
        "Sumários sintetizados por cluster",
        comunidades,
    )

    band2_h = max(
        pad_top + legenda_h + card_gap + com_h + pad_bottom,
        pad_top + fb_card_h + pad_bottom,
        pad_top + sim_inner_h + pad_bottom,
    )

    # 2A: Legenda
    band2_inner_h = band2_h - pad_top - pad_bottom
    add_group("grp_legenda", "LEGENDA — Cores do Graph View", 0, band2_y, col_w, band2_h, COLORS["hub"])
    add_card(
        "card_legenda",
        legenda_txt,
        pad_x,
        band2_y + pad_top,
        inner_w,
        legenda_h,
        COLORS["hub"],
        parent_group="grp_legenda",
    )
    com_y = band2_y + pad_top + legenda_h + card_gap
    add_card(
        "card_comunidades",
        com_txt,
        pad_x,
        com_y,
        inner_w,
        min(band2_y + band2_h - pad_bottom - com_y, com_h + 64),
        COLORS["comunidade"],
        parent_group="grp_legenda",
    )

    # 2B: Feedback (2 cards lado a lado)
    add_group(
        "grp_feedback",
        "CAMADA 7 — Retroalimentação (log-feedback)",
        fb_x,
        band2_y,
        fb_w,
        band2_h,
        COLORS["feedback"],
    )
    fb_left_w = 680
    fb_right_w = fb_w - 2 * pad_x - fb_left_w - card_gap
    add_card(
        "card_feedback_table",
        fb_table_txt,
        fb_x + pad_x,
        band2_y + pad_top,
        fb_left_w,
        min(band2_inner_h, fb_table_h + 64),
        COLORS["feedback"],
        parent_group="grp_feedback",
    )
    add_card(
        "card_feedback_loop",
        fb_loop_txt,
        fb_x + pad_x + fb_left_w + card_gap,
        band2_y + pad_top,
        fb_right_w,
        min(band2_inner_h, 245 + 64),
        COLORS["feedback"],
        parent_group="grp_feedback",
    )

    # 2C: Simulações (1 ou 2 cards lado a lado, ou tabela se 3+)
    add_group(
        "grp_simulacoes",
        "CAMADA 6 — Na Prática: Simulações Reais (evaluate-job)",
        sim_x,
        band2_y,
        sim_w,
        band2_h,
        COLORS["simulacao"],
    )
    sim_render_h = min(band2_inner_h, sim_inner_h + 64)
    if len(sim_cards_data) == 0:
        add_card(
            "card_sims_empty",
            "### ⚪ Nenhuma Simulação Ainda\n\nExecute `zaedro_brain.py evaluate-job` para gerar sua primeira avaliação.",
            sim_x + pad_x,
            band2_y + pad_top,
            sim_w - 2 * pad_x,
            sim_render_h,
            COLORS["simulacao"],
            parent_group="grp_simulacoes",
        )
    elif len(sim_cards_data) == 1:
        cid, stxt, scol, _ = sim_cards_data[0]
        add_card(
            cid,
            stxt,
            sim_x + pad_x,
            band2_y + pad_top,
            sim_w - 2 * pad_x,
            sim_render_h,
            scol,
            parent_group="grp_simulacoes",
        )
    else:
        half_w = (sim_w - 2 * pad_x - card_gap) // 2
        for i, (cid, stxt, scol, _) in enumerate(sim_cards_data):
            add_card(
                cid,
                stxt,
                sim_x + pad_x + i * (half_w + card_gap),
                band2_y + pad_top,
                half_w,
                sim_render_h,
                scol,
                parent_group="grp_simulacoes",
            )

    # Setas do loop fechado (zero cruzamentos!)
    edges.append({
        "id": "edge_decisoes_simulacoes",
        "fromNode": "grp_decisoes",
        "fromSide": "bottom",
        "toNode": "grp_simulacoes",
        "toSide": "top",
        "color": COLORS["decisao"],
        "label": "evaluate-job gera simulação",
    })
    edges.append({
        "id": "edge_simulacoes_feedback",
        "fromNode": "grp_simulacoes",
        "fromSide": "left",
        "toNode": "grp_feedback",
        "toSide": "right",
        "color": COLORS["feedback"],
        "label": "Resultado real",
    })
    edges.append({
        "id": "edge_feedback_positivos",
        "fromNode": "grp_feedback",
        "fromSide": "top",
        "toNode": "grp_positivos",
        "toSide": "bottom",
        "color": COLORS["feedback"],
        "label": "log-feedback recalibra pesos no YAML",
    })

    stats = _validate_canvas(vault, nodes, edges, group_children)

    payload = {"nodes": nodes, "edges": edges}
    atomic_write_text(target_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    stats["out_path"] = str(target_path)
    return stats


# =============================================================================
# Canvas focal explicado (evaluate-job --explain-graph) — JSON Canvas Spec v1.0
# =============================================================================

CANVAS_NODE_TYPES = {"text", "file", "link", "group"}
CANVAS_SIDES = {"top", "right", "bottom", "left"}
CANVAS_ENDS = {"none", "arrow"}
_PRESET_COLOR_RE = re.compile(r"^(?:[1-6]|#[0-9a-fA-F]{6})$")


def validate_json_canvas(data: dict[str, Any], vault: Path | None = None) -> None:
    """Valida a estrutura exigida pela JSON Canvas Spec 1.0 (jsoncanvas.org)."""
    assert set(data) <= {"nodes", "edges"}, f"Chaves de topo inválidas: {set(data)}"
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    ids: set[str] = set()
    for n in nodes:
        for key in ("id", "type", "x", "y", "width", "height"):
            assert key in n, f"Nó sem '{key}': {n}"
        assert n["type"] in CANVAS_NODE_TYPES, f"Tipo de nó inválido: {n['type']}"
        assert n["id"] not in ids, f"ID duplicado: {n['id']}"
        ids.add(n["id"])
        assert all(isinstance(n[k], int) for k in ("x", "y", "width", "height")), f"Coordenadas não inteiras em {n['id']}"
        assert n["width"] > 0 and n["height"] > 0
        if "color" in n:
            assert _PRESET_COLOR_RE.match(n["color"]), f"Cor inválida em {n['id']}: {n['color']}"
        if n["type"] == "text":
            assert isinstance(n.get("text"), str)
        elif n["type"] == "file":
            assert isinstance(n.get("file"), str) and n["file"]
            if vault is not None:
                assert (Path(vault) / n["file"]).exists(), f"Arquivo inexistente no nó {n['id']}: {n['file']}"
        elif n["type"] == "link":
            assert isinstance(n.get("url"), str)
    for e in edges:
        for key in ("id", "fromNode", "toNode"):
            assert key in e, f"Aresta sem '{key}': {e}"
        assert e["id"] not in ids, f"ID duplicado: {e['id']}"
        ids.add(e["id"])
        assert e["fromNode"] in {n["id"] for n in nodes} and e["toNode"] in {n["id"] for n in nodes}, f"Aresta órfã: {e}"
        for side_key in ("fromSide", "toSide"):
            if side_key in e:
                assert e[side_key] in CANVAS_SIDES
        for end_key in ("fromEnd", "toEnd"):
            if end_key in e:
                assert e[end_key] in CANVAS_ENDS
        if "color" in e:
            assert _PRESET_COLOR_RE.match(e["color"]), f"Cor inválida na aresta {e['id']}"


def build_explain_canvas(
    res: dict[str, Any],
    vault: Path = DEFAULT_VAULT,
    slug: str = "simulacao",
    sim_path: Path | None = None,
) -> Path:
    """Gera 10_Simulacoes/Sim_Explicada_<slug>.canvas com apenas os neurônios que dispararam na decisão."""
    vault = Path(vault)
    focal = slug[4:] if slug.startswith("Sim_") else slug
    out = vault / "10_Simulacoes" / f"Sim_Explicada_{focal}.canvas"
    rel_by_stem = {
        p.stem: str(p.relative_to(vault)).replace("\\", "/")
        for p in iter_markdown(vault)
    }

    # Agrega contribuições por neurônio, separando Camada 1 (veto) de Camada 2 (score)
    def aggregate(signals: list[tuple[str, float, str]]) -> list[tuple[str, float, str]]:
        acc: dict[str, list[Any]] = {}
        for name, val, desc in signals:
            if name in acc:
                acc[name][0] += val
                acc[name][1].append(desc)
            else:
                acc[name] = [val, [desc]]
        return [(k, round(v[0], 3), " · ".join(v[1])) for k, v in acc.items()]

    model_sig = aggregate(res.get("model_signals", [s for s in res["signals"] if s[1] >= 0]))
    veto_sig = aggregate(res.get("veto_signals", [s for s in res["signals"] if s[1] < 0]))

    node_w, node_h, gap = 420, 150, 40
    col_left, col_mid, col_right = 0, 640, 1340
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    verdict = res["verdict"]
    v_color = COLORS["skill"] if verdict == "APROVAR" else COLORS["restricao"] if verdict == "VETAR" else COLORS["aprendizado"]
    header = (
        f"# 🔬 Decisão Explicada — {res['company']} · {res['title']}\n\n"
        f"Apenas os neurônios que **dispararam** nesta avaliação. Arestas carregam a contribuição (`peso × confiança × fator`).\n"
        f"🟢 Camada 2 (score) à esquerda · 🔴 Camada 1 (Hard Vetos) à direita."
    )
    nodes.append({"id": "explain_header", "type": "text", "text": header, "x": col_left, "y": 0,
                  "width": col_right + node_w, "height": 170, "color": COLORS["hub"]})

    top = 230
    decision_text = (
        f"## {('🟢' if verdict == 'APROVAR' else '🔴' if verdict == 'VETAR' else '🟡')} {verdict} · `{res['score']}%`\n\n"
        f"- **Motor:** `{res.get('engine', 'heuristic_ts')}`\n"
        f"- **Score heurístico:** `{res.get('heuristic_score', res['score'])}%`\n"
        f"- **Score amostrado (TS):** `{res.get('sampled_score', res['score'])}%`\n"
        f"- **Propensão registrada:** `{res.get('propensity', 1.0)}`\n"
        f"- **Feedbacks rotulados:** `{res.get('labeled_feedback', 0)}`"
    )
    if res.get("veto_reasons"):
        decision_text += "\n\n**Vetos:**\n" + "\n".join(f"- {r}" for r in res["veto_reasons"])
    n_rows = max(len(model_sig), len(veto_sig), 1)
    col_h = n_rows * node_h + (n_rows - 1) * gap
    dec_h = max(360, min(col_h, 520))
    dec_y = top + max(0, (col_h - dec_h) // 2)
    nodes.append({"id": "explain_decision", "type": "text", "text": decision_text, "x": col_mid, "y": dec_y,
                  "width": 560, "height": dec_h, "color": v_color})

    def neuron_node(nid: str, stem: str, x: int, y: int, color: str) -> dict[str, Any]:
        if stem in rel_by_stem:
            return {"id": nid, "type": "file", "file": rel_by_stem[stem], "x": x, "y": y,
                    "width": node_w, "height": node_h, "color": color}
        return {"id": nid, "type": "text", "text": f"### `{stem}`\n\n_Nó ausente no cofre_", "x": x, "y": y,
                "width": node_w, "height": node_h, "color": color}

    for i, (stem, val, desc) in enumerate(model_sig):
        nid = f"pos_{i}_{zb.sanitize_slug(stem)}"
        color = COLORS["skill"] if val >= 0 else COLORS["aprendizado"]
        nodes.append(neuron_node(nid, stem, col_left, top + i * (node_h + gap), color))
        edges.append({"id": f"edge_{nid}", "fromNode": nid, "fromSide": "right", "toNode": "explain_decision",
                      "toSide": "left", "toEnd": "arrow", "color": color, "label": f"{val:+.3f} · {desc[:60]}"})

    for i, (stem, val, desc) in enumerate(veto_sig):
        nid = f"veto_{i}_{zb.sanitize_slug(stem)}"
        nodes.append(neuron_node(nid, stem, col_right, top + i * (node_h + gap), COLORS["restricao"]))
        edges.append({"id": f"edge_{nid}", "fromNode": nid, "fromSide": "left", "toNode": "explain_decision",
                      "toSide": "right", "toEnd": "arrow", "color": COLORS["restricao"], "label": f"VETO {val:+.3f} · {desc[:50]}"})

    bottom = top + col_h + 80
    if sim_path is not None and Path(sim_path).exists():
        rel = str(Path(sim_path).resolve().relative_to(vault.resolve())).replace("\\", "/")
        nodes.append({"id": "explain_simulation", "type": "file", "file": rel, "x": col_mid, "y": bottom,
                      "width": 560, "height": 260, "color": COLORS["simulacao"]})
        edges.append({"id": "edge_decision_simulation", "fromNode": "explain_decision", "fromSide": "bottom",
                      "toNode": "explain_simulation", "toSide": "top", "toEnd": "arrow", "color": COLORS["simulacao"],
                      "label": "registrada em 10_Simulacoes/"})
        bottom += 260 + 60

    feats = "\n".join(
        f"| `{n}` | `{v}` |" for n, v in zip(res.get("feature_names", []), res.get("feature_vector", []))
    )
    if feats:
        nodes.append({"id": "explain_features", "type": "text",
                      "text": "### 🧮 Vetor de Features (Camada 2)\n\n| Feature | Valor |\n|---|---:|\n" + feats,
                      "x": col_left, "y": bottom, "width": node_w, "height": 120 + 34 * len(res["feature_vector"]),
                      "color": COLORS["projeto"]})

    payload = {"nodes": nodes, "edges": edges}
    validate_json_canvas(payload, vault)
    atomic_write_text(out, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera o Canvas visual do Zaedro Brain.")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT).")
    parser.add_argument("--out", default=None, help="Caminho de saída do arquivo .canvas.")
    args = parser.parse_args(argv)

    stats = build_canvas(resolve_vault(args.vault), Path(args.out) if args.out else None)
    print(
        f"OK: Canvas gerado e validado em {stats['out_path']} "
        f"({stats['groups']} grupos, {stats['cards']} cards, {stats['edges']} conexões, "
        f"{stats['linked_files']} arquivos reais espelhados)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
