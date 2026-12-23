"""
Índice derivado SQLite FTS5 do cofre Zaedro_Brain (Fase 6 — Memória e contexto).

Regras obrigatórias:
- Tokenizador FTS5: `unicode61 remove_diacritics 2` (trata acentos em português).
- Arquivo derivado (`<vault>/.zaedro_index.sqlite`), ignorado pelo Git e reconstruído exclusivamente
  a partir das notas Markdown do cofre (nunca editado à mão nem fonte de verdade).
- Indexa cada nota inteira (`kind="note"`).
- Notas acima de ~450 tokens ganham também seções H2/H3 (`kind="section"`) de ~200 a 400 tokens,
  cada uma com cabeçalho contextual: "<título> > <caminho do título>, tipo: <type>, camada: <layer>".
- Indexa as arestas tipadas (`supports`, `evidence_for`, `causes`, `inhibits`, `recalibrates`) e
  wikilinks simples para expansão rápida de 1 salto no compilador de contexto.
- Sem embeddings nesta fase (BM25 puro como linha de base).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import zaedro_brain as zb  # noqa: E402
from vault_io import FRONTMATTER_RE, force_utf8_stdio, is_hidden, iter_markdown, parse_frontmatter, resolve_vault  # noqa: E402

INDEX_FILENAME = ".zaedro_index.sqlite"
INDEX_SCHEMA_VERSION = "2"  # 2: coluna search_text sem listas de [[links]] (Fase 7)

LONG_NOTE_TOKEN_THRESHOLD = 450
SECTION_MIN_TOKENS = 180
SECTION_TARGET_MAX_TOKENS = 400

TYPED_LINK_RE = re.compile(r"^\s*-\s*([a-z_]+)::\s*\[\[([^\]|#\\]+)", flags=re.M)
WIKILINK_RE = re.compile(r"\[\[([^\]|#\\]+)")
HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")
# Blocos XML de primeiro nível da persona (`<hard_rules>`, `<values>` ...) contam como H2 para o fatiamento.
XML_BLOCK_RE = re.compile(r"^<([a-z_]+)>\s*$")
FTS_WORD_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ_]+")
# Texto de busca (Fase 7): item de lista que é só um [[link]] (com ou sem `relação::`) e comentários %% ... %%
LINK_ONLY_LINE_RE = re.compile(r"^\s*[-*]\s*(?:[a-z_]+::\s*)?\[\[[^\]]+\]\]\s*$")
OBSIDIAN_COMMENT_RE = re.compile(r"%%.*?%%", flags=re.S)
TABLE_LINK_RE = re.compile(r"\[\[[^\]]+\]\]")

# Stopwords PT + EN (sem acentos, pois normalizamos antes de filtrar)
STOPWORDS_PT_EN = frozenset({
    # Português
    "a", "as", "o", "os", "um", "uma", "uns", "umas",
    "de", "da", "das", "do", "dos", "em", "na", "nas", "no", "nos",
    "por", "pela", "pelas", "pelo", "pelos", "para", "pra", "com", "sem", "sob", "sobre",
    "entre", "ate", "apos", "ante", "desde", "contra",
    "e", "ou", "mas", "porem", "contudo", "todavia", "nem", "se", "que", "porque", "pois",
    "como", "qual", "quais", "quando", "onde", "quem", "quanto", "quantos", "quanta", "quantas",
    "este", "esta", "estes", "estas", "isto", "esse", "essa", "esses", "essas", "isso",
    "aquele", "aquela", "aqueles", "aquelas", "aquilo",
    "eu", "tu", "ele", "ela", "nos", "vos", "eles", "elas", "voce", "voces",
    "meu", "minha", "meus", "minhas", "seu", "sua", "seus", "suas", "nosso", "nossa",
    "ser", "sou", "es", "e", "somos", "sao", "era", "foi", "foram", "seja", "sejam",
    "estar", "esta", "estao", "estava", "esteve",
    "ter", "tem", "temos", "tinha", "teve", "ha", "havia",
    "fazer", "faz", "fez", "pode", "podem", "deve", "devem",
    "mais", "menos", "muito", "muita", "muitos", "muitas", "pouco", "todo", "toda", "todos", "todas",
    "ja", "ainda", "tambem", "so", "somente", "apenas", "nao", "sim", "aqui", "ali", "la",
    # Verbos e muletas de conversa (Fase 7): sem conteúdo, puxavam notas longas em perguntas naturais
    "quero", "queria", "preciso", "precisa", "devo", "posso", "consigo", "vou", "vai", "estou", "tenho",
    "saber", "dizer", "disse", "acho", "achar", "vale", "pena", "melhor", "melhorar", "realmente",
    "fui", "me", "mim", "comigo", "te", "lhe", "lo", "la", "isso", "ai", "entao", "tipo", "coisa", "algo",
    "qualquer", "cada", "outro", "outra", "depois", "antes", "agora", "hoje",
    # Inglês
    "the", "an", "and", "or", "but", "if", "in", "on", "at", "to", "for", "of", "by", "with", "from",
    "about", "into", "through", "during", "before", "after", "above", "below", "between",
    "is", "am", "are", "was", "were", "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "will", "would", "shall", "should", "can", "could", "may", "might", "must",
    "what", "which", "who", "whom", "whose", "where", "when", "why", "how",
    "this", "that", "these", "those", "it", "its", "they", "them", "their", "we", "our", "you", "your",
    "not", "no", "yes", "all", "any", "some", "more", "most", "other", "such", "only", "own", "so", "than", "too", "very",
})


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def estimate_tokens(text: str) -> int:
    """Estimador determinístico e conservador de tokens (~4 caracteres/token para PT/EN)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def strip_frontmatter(text: str) -> str:
    m = FRONTMATTER_RE.match(text)
    return text[m.end():] if m else text


def index_path_for(vault: Path) -> Path:
    return Path(vault).resolve() / INDEX_FILENAME


def _vault_signature(vault: Path) -> str:
    """Assinatura determinística do estado atual dos .md do cofre (caminho, tamanho, mtime_ns)."""
    vault = Path(vault).resolve()
    parts: list[str] = [INDEX_SCHEMA_VERSION]
    for md in iter_markdown(vault):
        if is_hidden(md, vault) or md.name == zb.DASHBOARD_NAME:
            continue
        try:
            st = md.stat()
        except OSError:
            continue
        rel = str(md.relative_to(vault)).replace("\\", "/")
        parts.append(f"{rel}|{st.st_size}|{st.st_mtime_ns}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _pack_units(units: list[str], joiner: str, max_tokens: int) -> list[str]:
    """Agrupa unidades consecutivas (parágrafos ou linhas) em blocos de até `max_tokens`.

    Uma unidade que sozinha passa do limite vira um bloco próprio (não há fronteira menor segura para cortar).
    """
    chunks: list[str] = []
    buf: list[str] = []
    for unit in units:
        candidate = joiner.join(buf + [unit]) if buf else unit
        if buf and estimate_tokens(candidate) > max_tokens:
            chunks.append(joiner.join(buf))
            buf = [unit]
        else:
            buf.append(unit)
    if buf:
        chunks.append(joiner.join(buf))
    return chunks


def split_markdown_sections(
    body: str,
    *,
    title: str,
    note_type: str,
    layer: str,
    min_tokens: int = SECTION_MIN_TOKENS,
    max_tokens: int = SECTION_TARGET_MAX_TOKENS,
) -> list[dict[str, Any]]:
    """Divide uma nota longa em seções H2/H3 de ~200-400 tokens com cabeçalho contextual."""
    lines = body.splitlines()
    raw_sections: list[tuple[str, list[str]]] = []

    current_h2 = ""
    current_h3 = ""
    current_lines: list[str] = []

    def _cur_path() -> str:
        if current_h2 and current_h3:
            return f"{current_h2} > {current_h3}"
        if current_h2:
            return current_h2
        if current_h3:
            return current_h3
        return "Introdução"

    for line in lines:
        hm = HEADING_RE.match(line)
        xm = None if hm else XML_BLOCK_RE.match(line)
        if hm or xm:
            if any(ln.strip() for ln in current_lines):
                raw_sections.append((_cur_path(), current_lines))
            if hm:
                level = len(hm.group(1))
                heading_text = hm.group(2).strip()
            else:
                level = 2
                heading_text = xm.group(1)
            if level == 2:
                current_h2 = heading_text
                current_h3 = ""
            else:
                current_h3 = heading_text
            current_lines = [line]
        else:
            current_lines.append(line)

    if any(ln.strip() for ln in current_lines):
        raw_sections.append((_cur_path(), current_lines))

    # Fatiamento por parágrafo de seções > max_tokens e agrupamento de seções curtas < min_tokens
    normalized: list[tuple[str, str]] = []
    for hpath, sec_lines in raw_sections:
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        if estimate_tokens(sec_text) <= max_tokens:
            normalized.append((hpath, sec_text))
        else:
            # Fatiamento por parágrafo respeitando max_tokens; parágrafo que sozinho estoura (tabela, bloco XML
            # sem linha em branco) é fatiado por linhas antes do empacotamento.
            units: list[str] = []
            for para in (p.strip() for p in re.split(r"\n\s*\n", sec_text)):
                if not para:
                    continue
                if estimate_tokens(para) > max_tokens:
                    units.extend(_pack_units(para.splitlines(), "\n", max_tokens))
                else:
                    units.append(para)
            for part_idx, chunk in enumerate(_pack_units(units, "\n\n", max_tokens), start=1):
                suffix = f" (parte {part_idx})" if part_idx > 1 else ""
                normalized.append((f"{hpath}{suffix}", chunk))

    # Agrupa seções adjacentes muito curtas (< min_tokens) se juntas couberem em max_tokens
    merged: list[tuple[str, str]] = []
    for hpath, sec_text in normalized:
        if merged and estimate_tokens(merged[-1][1]) < min_tokens:
            prev_path, prev_text = merged[-1]
            combined = prev_text + "\n\n" + sec_text
            if estimate_tokens(combined) <= max_tokens:
                merged[-1] = (f"{prev_path} / {hpath}", combined)
                continue
        merged.append((hpath, sec_text))

    out: list[dict[str, Any]] = []
    for idx, (hpath, sec_text) in enumerate(merged, start=1):
        header = f"{title} > {hpath}, tipo: {note_type}, camada: {layer}"
        full_content = f"[{header}]\n{sec_text}"
        out.append({
            "section_index": idx,
            "heading_path": hpath,
            "context_header": header,
            "content": full_content,
            "token_count": estimate_tokens(full_content),
        })
    return out


def search_text_for(content: str) -> str:
    """Texto que entra no FTS5 (o conteúdo exibido no pacote continua completo).

    Remove itens de lista que são só um [[link]], os [[links]] de linhas de tabela e os comentários %% ... %%
    (incluindo o marcador do bloco de relações tipadas). A vizinhança de uma nota já entra pelo estágio 3 do
    compilador (expansão de 1 salto); indexar o nome do vizinho como texto fazia notas-hub, domínios e
    simulações casarem com qualquer pergunta que citasse a nota vizinha.
    """
    text = OBSIDIAN_COMMENT_RE.sub(" ", content)
    kept: list[str] = []
    for line in text.splitlines():
        if LINK_ONLY_LINE_RE.match(line):
            continue
        if line.lstrip().startswith("|"):
            line = TABLE_LINK_RE.sub(" ", line)
        kept.append(line)
    return "\n".join(kept)


def _extract_edges(raw_text: str) -> list[tuple[str, str]]:
    """Extrai (dst_stem, relation) de uma nota, priorizando relações tipadas sobre wikilinks genéricos."""
    typed_by_dst: dict[str, set[str]] = {}
    for rel, target in TYPED_LINK_RE.findall(raw_text):
        t = target.strip()
        if t and t != "links":
            typed_by_dst.setdefault(t, set()).add(rel.strip())

    edges: list[tuple[str, str]] = []
    for dst, rels in sorted(typed_by_dst.items()):
        for rel in sorted(rels):
            edges.append((dst, rel))

    for target in sorted(set(WIKILINK_RE.findall(raw_text))):
        t = target.strip()
        if t and t != "links" and t not in typed_by_dst:
            edges.append((t, "wikilink"))

    return edges


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;

        DROP TABLE IF EXISTS meta;
        DROP TABLE IF EXISTS docs;
        DROP TABLE IF EXISTS docs_fts;
        DROP TABLE IF EXISTS edges;

        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE docs (
            doc_id INTEGER PRIMARY KEY AUTOINCREMENT,
            stem TEXT NOT NULL,
            rel TEXT NOT NULL,
            kind TEXT NOT NULL,
            section_index INTEGER NOT NULL DEFAULT 0,
            heading_path TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            type TEXT NOT NULL,
            layer TEXT NOT NULL,
            status TEXT NOT NULL,
            trust TEXT NOT NULL,
            weight REAL NOT NULL,
            confidence REAL NOT NULL,
            updated TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            superseded_by TEXT NOT NULL,
            derived INTEGER NOT NULL,
            tags TEXT NOT NULL,
            token_count INTEGER NOT NULL,
            content TEXT NOT NULL,
            search_text TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE docs_fts USING fts5(
            stem,
            title,
            heading_path,
            tags,
            search_text,
            content='docs',
            content_rowid='doc_id',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE TABLE edges (
            src_stem TEXT NOT NULL,
            dst_stem TEXT NOT NULL,
            relation TEXT NOT NULL,
            PRIMARY KEY (src_stem, dst_stem, relation)
        );

        CREATE INDEX idx_docs_stem ON docs(stem);
        CREATE INDEX idx_docs_type ON docs(type);
        CREATE INDEX idx_docs_layer ON docs(layer);
        CREATE INDEX idx_edges_src ON edges(src_stem);
        CREATE INDEX idx_edges_dst ON edges(dst_stem);
        """
    )


def _norm_str_field(val: Any) -> str:
    if val in (None, "", []):
        return ""
    return str(val).strip()


def rebuild_index(vault: Path | None = None, db_path: Path | None = None) -> dict[str, Any]:
    """Reconstrói o índice SQLite FTS5 inteiro exclusivamente a partir das notas do cofre."""
    vault = resolve_vault(vault).resolve()
    target_db = Path(db_path) if db_path else index_path_for(vault)
    target_db.parent.mkdir(parents=True, exist_ok=True)

    sig = _vault_signature(vault)
    nodes = zb.load_graph(vault)

    # Constrói num arquivo temporário exclusivo deste processo e troca com os.replace já com a conexão fechada.
    # O PID no nome evita colisão quando Claude Code e agy rodam o servidor `brain` ao mesmo tempo.
    tmp_db = target_db.with_name(f".{target_db.name}.{os.getpid()}.tmp")
    for suffix in ("", "-shm", "-wal"):
        p_old = Path(str(tmp_db) + suffix)
        if p_old.exists():
            try:
                p_old.unlink()
            except OSError:
                pass

    note_count = 0
    section_count = 0
    edge_count = 0

    conn = sqlite3.connect(str(tmp_db))
    try:
        _init_schema(conn)
        cur = conn.cursor()

        for n in nodes:
            raw_text = n["path"].read_text(encoding="utf-8", errors="ignore")
            meta = n.get("meta") or parse_frontmatter(raw_text)
            body = strip_frontmatter(raw_text).strip()
            tags_str = " ".join(n.get("tags", []))
            tok = estimate_tokens(body)
            body_search = search_text_for(body)
            derived_flag = 1 if str(meta.get("derived", "")).lower() == "true" else 0

            row_common = (
                n["stem"],
                n["rel"],
                n["title"],
                n["type"],
                n["layer"],
                n["status"],
                _norm_str_field(meta.get("trust")),
                float(n["weight"]),
                float(n["confidence"]),
                _norm_str_field(meta.get("updated")),
                _norm_str_field(meta.get("valid_from")),
                _norm_str_field(meta.get("valid_to")),
                _norm_str_field(meta.get("superseded_by")),
                derived_flag,
                tags_str,
            )

            # 1. Indexa a nota inteira
            cur.execute(
                """
                INSERT INTO docs (
                    stem, rel, kind, section_index, heading_path,
                    title, type, layer, status, trust, weight, confidence,
                    updated, valid_from, valid_to, superseded_by, derived, tags,
                    token_count, content, search_text
                ) VALUES (?, ?, 'note', 0, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row_common[0], row_common[1],
                    *row_common[2:],
                    tok,
                    body,
                    body_search,
                ),
            )
            doc_id = cur.lastrowid
            cur.execute(
                "INSERT INTO docs_fts(rowid, stem, title, heading_path, tags, search_text) VALUES (?, ?, ?, '', ?, ?)",
                (doc_id, n["stem"], n["title"], tags_str, body_search),
            )
            note_count += 1

            # 2. Se nota longa (> ~450 tokens), indexa também seções H2/H3 com cabeçalho contextual
            if tok > LONG_NOTE_TOKEN_THRESHOLD:
                sections = split_markdown_sections(
                    body,
                    title=n["title"],
                    note_type=n["type"],
                    layer=n["layer"],
                )
                for sec in sections:
                    sec_search = search_text_for(sec["content"])
                    cur.execute(
                        """
                        INSERT INTO docs (
                            stem, rel, kind, section_index, heading_path,
                            title, type, layer, status, trust, weight, confidence,
                            updated, valid_from, valid_to, superseded_by, derived, tags,
                            token_count, content, search_text
                        ) VALUES (?, ?, 'section', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row_common[0], row_common[1],
                            sec["section_index"],
                            sec["heading_path"],
                            *row_common[2:],
                            sec["token_count"],
                            sec["content"],
                            sec_search,
                        ),
                    )
                    sec_doc_id = cur.lastrowid
                    cur.execute(
                        "INSERT INTO docs_fts(rowid, stem, title, heading_path, tags, search_text) VALUES (?, ?, ?, ?, ?, ?)",
                        (sec_doc_id, n["stem"], n["title"], sec["heading_path"], tags_str, sec_search),
                    )
                    section_count += 1

            # 3. Indexa arestas tipadas e wikilinks
            for dst_stem, rel in _extract_edges(raw_text):
                if dst_stem == n["stem"]:
                    continue
                cur.execute(
                    "INSERT OR IGNORE INTO edges(src_stem, dst_stem, relation) VALUES (?, ?, ?)",
                    (n["stem"], dst_stem, rel),
                )
                edge_count += cur.rowcount

        cur.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)", (INDEX_SCHEMA_VERSION,))
        cur.execute("INSERT INTO meta(key, value) VALUES ('vault_signature', ?)", (sig,))
        cur.execute("INSERT INTO meta(key, value) VALUES ('note_count', ?)", (str(note_count),))
        cur.execute("INSERT INTO meta(key, value) VALUES ('section_count', ?)", (str(section_count),))
        cur.execute("INSERT INTO meta(key, value) VALUES ('edge_count', ?)", (str(edge_count),))
        conn.commit()
        # Troca para DELETE antes de fechar para consolidar tudo em um único arquivo antes do replace
        conn.execute("PRAGMA journal_mode = DELETE;")
    finally:
        conn.close()

    try:
        replaced = _replace_with_retry(tmp_db, target_db)
    finally:
        for suffix in ("", "-shm", "-wal"):
            p_extra = Path(str(tmp_db) + suffix)
            if p_extra.exists():
                try:
                    p_extra.unlink()
                except OSError:
                    pass

    return {
        "db_path": str(target_db),
        "vault_signature": sig,
        "notes": note_count,
        "sections": section_count,
        "edges": edge_count,
        "replaced": replaced,
    }


def _replace_with_retry(tmp_db: Path, target_db: Path, attempts: int = 8) -> bool:
    """Troca o índice com os.replace, tolerando leitura simultânea por outro processo no Windows.

    Se o arquivo continuar travado e já existir um índice anterior, mantém o anterior (fica defasado até a
    próxima chamada, que tenta de novo) em vez de derrubar a ferramenta. Sem índice anterior, propaga o erro.
    """
    for attempt in range(attempts):
        try:
            os.replace(tmp_db, target_db)
            return True
        except PermissionError:
            if attempt == attempts - 1:
                if target_db.is_file():
                    print(
                        f"[indice] aviso: {target_db.name} em uso por outro processo; mantendo o índice anterior.",
                        file=sys.stderr,
                    )
                    return False
                raise
            time.sleep(0.05 * (attempt + 1))
    return False


def ensure_index(vault: Path | None = None, db_path: Path | None = None) -> Path:
    """Garante que o índice FTS5 existe e está sincronizado com as notas atuais do cofre."""
    vault = resolve_vault(vault).resolve()
    target_db = Path(db_path) if db_path else index_path_for(vault)
    current_sig = _vault_signature(vault)

    if target_db.is_file():
        try:
            conn = sqlite3.connect(str(target_db))
            try:
                row = conn.execute("SELECT value FROM meta WHERE key = 'vault_signature'").fetchone()
                if row and row[0] == current_sig:
                    return target_db
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    rebuild_index(vault, db_path=target_db)
    return target_db


# Plural leve do português, do sufixo mais específico ao mais genérico: (sufixo, quantos caracteres cortar).
# Como a consulta usa prefixo (`termo*`), cortar o plural só amplia: a forma original continua casando.
_PLURAL_SUFFIXES = (("oes", 3), ("aes", 3), ("res", 2), ("zes", 2), ("ses", 2), ("s", 1))
_MIN_STEM_LEN = 4


def _fold_plural(norm_token: str) -> str:
    """'regras' -> 'regra', 'agregadores' -> 'agregador', 'decisoes' -> 'decis'. Recebe o token sem acento."""
    for suffix, cut in _PLURAL_SUFFIXES:
        if norm_token.endswith(suffix):
            # Vale só o sufixo mais específico; se o radical ficaria curto, mantém o token como veio.
            return norm_token[:-cut] if len(norm_token) - cut >= _MIN_STEM_LEN else norm_token
    return norm_token


# Radicalização leve do português (Fase 7), aplicada depois do plural: sufixos derivacionais e de gênero,
# do mais longo ao mais curto. Vale o primeiro que deixa um radical de pelo menos 4 letras.
# Exemplos: salarial -> salar, salario -> salari (o prefixo salari* casa com salarial), monetaria/monetario -> monet,
# recrutadora/recrutador -> recrut, entrevistador -> entrevist, indicado/indicacao -> indic, senioridade -> senior.
_STEM_SUFFIXES = (
    "izacoes", "izacao", "amentos", "imentos", "amento", "imento", "acoes", "icoes", "acao", "icao",
    "mente", "idades", "idade", "ismos", "ismo", "istas", "ista", "adoras", "adores", "adora", "ador",
    "ancias", "encias", "ancia", "encia", "antes", "ante", "arios", "arias", "ario", "aria",
    "ial", "ais", "al", "ivos", "ivas", "ivo", "iva", "ados", "adas", "ado", "ada", "idos", "idas", "ido", "ida",
    "eis", "el", "oes", "aes", "es", "os", "as", "o", "a", "e",
)

# Glossário EN -> PT do domínio do cofre (Fase 7). Vocabulário geral de carreira, currículo e engenharia,
# não a lista de perguntas do gold set. Entra em OR com o termo original, então não remove nenhum casamento.
EN_PT_GLOSSARY: dict[str, tuple[str, ...]] = {
    "salary": ("salario", "salarial"), "wage": ("salario",), "pay": ("salario",), "compensation": ("salario",),
    "expectation": ("pretensao",), "expectations": ("pretensao",),
    "internship": ("estagio",), "intern": ("estagio",), "seniority": ("senioridade",), "senior": ("senioridade",),
    "job": ("vaga",), "jobs": ("vaga",), "role": ("vaga",), "roles": ("vaga",), "position": ("vaga",), "opening": ("vaga",),
    "apply": ("aplicar", "candidatura"), "applying": ("aplicar", "candidatura"), "application": ("candidatura",),
    "applications": ("candidatura",), "applicant": ("candidato",), "candidate": ("candidato",), "candidates": ("candidato",),
    "aggregator": ("agregador",), "aggregators": ("agregador",), "recruiter": ("recrutador",), "recruiters": ("recrutador",),
    "hiring": ("contratacao",), "hire": ("contratacao",), "resume": ("curriculo",), "resumes": ("curriculo",),
    "cv": ("curriculo",), "hidden": ("oculto", "invisivel", "escondido"), "invisible": ("invisivel",),
    "white": ("branco",), "text": ("texto",), "reject": ("rejeita", "rejeicao"), "rejects": ("rejeita",),
    "rejection": ("rejeicao",), "automatically": ("automaticamente", "automatica"), "automated": ("automatizado",),
    "interview": ("entrevista",), "interviews": ("entrevista",), "interviewer": ("entrevistador",),
    "behavioral": ("comportamental",), "story": ("historia",), "stories": ("historia",),
    "prepare": ("preparacao", "preparar"), "preparation": ("preparacao",), "read": ("leitura", "ler"),
    "reading": ("leitura", "ler"), "spend": ("tempo",), "time": ("tempo",), "seconds": ("segundos",),
    "referral": ("indicacao",), "referrals": ("indicacao",), "conversion": ("conversao",), "rate": ("taxa",),
    "cold": ("frio",), "first": ("primeiras",), "hours": ("horas",), "week": ("semana",),
    "posting": ("publicada",), "posted": ("publicada",), "missing": ("falta",), "required": ("obrigatoria", "exigida"),
    "requirement": ("requisito",), "requirements": ("requisitos",), "test": ("teste",), "tests": ("teste",),
    "testing": ("teste",), "project": ("projeto",), "projects": ("projeto",), "game": ("jogo",),
    "development": ("desenvolvimento",), "currency": ("monetaria",), "mask": ("mascara",), "field": ("campo",),
    "form": ("formulario",), "value": ("valor",), "message": ("mensagem",), "messages": ("mensagem",),
    "title": ("titulo",), "titles": ("titulo",), "inflation": ("inflacao",), "scope": ("escopo",),
    "autonomy": ("autonomia",), "limit": ("limite",), "limits": ("limite",), "values": ("valores",),
    "identity": ("identidade",), "clinic": ("clinica",), "management": ("gestao",),
    "microservices": ("microsservicos",), "health": ("saude",), "evidence": ("evidencia",), "study": ("estudo",),
    "decision": ("decisao",), "decisions": ("decisao",), "rule": ("regra",), "rules": ("regra",),
    "columns": ("colunas",), "tables": ("tabelas",), "english": ("ingles",), "fluent": ("fluente",),
    "quality": ("qualidade",), "trap": ("armadilha",), "traps": ("armadilha",), "mass": ("massa",),
    "bulk": ("massa",), "daily": ("diario",), "career": ("carreira",), "skills": ("skill",),
    "learning": ("aprendizado",), "lesson": ("aprendizado",), "restriction": ("restricao",),
}


# Atenuação por tipo (Fase 7), fonte única para a busca crua e para o compilador de contexto.
# Notas que agregam outras (domínio, comunidade), registram rodadas (simulação), descrevem o projeto (plano)
# ou já estão no system prompt (persona) casam termos de muitas perguntas sem respondê-las.
TYPE_PRIORS: dict[str, float] = {
    "dominio": 0.6, "comunidade": 0.6, "hub": 0.6, "plano": 0.35, "simulacao": 0.35, "persona": 0.30,
}
# Quando a pergunta pede o tipo, a atenuação não se aplica (texto sem acento, palavra inteira).
TYPE_QUERY_RES: dict[str, re.Pattern[str]] = {
    "dominio": re.compile(r"\bdominios?\b"),
    "comunidade": re.compile(r"\bcomunidades?\b"),
    "hub": re.compile(r"\b(dashboard|painel|hub)\b"),
    "simulacao": re.compile(r"\bsimula"),
    "plano": re.compile(r"\b(plano|fases?|evolucao|roadmap)\b"),
    # "tom" sozinho casaria com "automático" e "valores" com "valores salariais": só formas inteiras
    "persona": re.compile(
        r"\b(zaedro|persona|personalidade|identidade|tom de voz|voz|autoidentificacao|quem e voce|quem voce e|seus valores)\b"
    ),
}


def type_priors_for(query: str) -> dict[str, float]:
    """Fatores de atenuação por tipo para esta pergunta (tipos pedidos explicitamente ficam com 1.0)."""
    norm = _strip_accents(query)
    return {t: f for t, f in TYPE_PRIORS.items() if not TYPE_QUERY_RES[t].search(norm)}


def _stem_light(norm_token: str) -> str:
    """Radical leve (sem acento, já sem plural). Devolve o próprio token quando nenhum corte é seguro."""
    for suffix in _STEM_SUFFIXES:
        if norm_token.endswith(suffix) and len(norm_token) - len(suffix) >= _MIN_STEM_LEN:
            return norm_token[: -len(suffix)]
    return norm_token


def _prefix_term(t: str) -> str:
    return f'"{t}"*' if len(t) >= 4 else f'"{t}"'


def _build_fts_query(raw_query: str, *, expand_morph: bool = False, glossary: bool = False) -> str:
    """Constrói consulta FTS5 segura com termos em OR.

    O BM25 já premia documentos que casam mais termos e, com os pesos por coluna, notas cujo nome ou título
    contém o termo. Exigir todos os termos (AND) favorecia notas-hub genéricas e devolvia vazio em perguntas
    naturais ("como negociar salário?").

    - `expand_morph`: acrescenta o radical leve de cada termo em OR (salário <-> salarial).
    - `glossary`: acrescenta a tradução PT dos termos em inglês do glossário do domínio (PT <-> EN sem embeddings).
    """
    raw_tokens = FTS_WORD_RE.findall(raw_query)
    if not raw_tokens:
        return ""
    # Remove stopwords PT/EN (preservando os termos originais caso tudo seja stopword) e reduz o plural
    content_tokens: list[str] = []
    seen: set[str] = set()

    def _add(term: str) -> None:
        if term and term not in seen:
            seen.add(term)
            content_tokens.append(term)

    for t in raw_tokens:
        norm = _strip_accents(t)
        if len(norm) < 2 or norm in STOPWORDS_PT_EN:
            continue
        sources = [norm]
        if glossary:
            sources.extend(EN_PT_GLOSSARY.get(norm.lower(), ()))
        for src in sources:
            folded = _fold_plural(src)
            _add(folded)
            if expand_morph:
                stem = _stem_light(folded)
                # Só acrescenta o radical quando ele de fato amplia: um prefixo já contido no termo original
                if stem != folded:
                    _add(stem)
    tokens = content_tokens or [t for t in raw_tokens if len(t) >= 2] or raw_tokens
    if expand_morph:
        # Remove termos cujo radical já está na lista (o prefixo do radical cobre o termo inteiro)
        stems = [t for t in tokens if len(t) >= 4]
        tokens = [t for t in tokens if not any(s != t and t.startswith(s) for s in stems)]
    # Prefix match (`token*`) ajuda na flexão morfológica em português (ex.: candidat* -> candidatura/candidaturas)
    return " OR ".join(_prefix_term(t) for t in tokens)


def search_bm25(
    query: str,
    vault: Path | None = None,
    *,
    db_path: Path | None = None,
    type_filter: str = "",
    layer_filter: str = "",
    kind: str = "all",
    limit: int = 10,
    include_expired: bool = False,
    include_superseded: bool = False,
    expand_morph: bool = True,
    glossary: bool = True,
    apply_type_priors: bool = True,
) -> list[dict[str, Any]]:
    """Executa busca BM25 sobre o índice SQLite FTS5 (unicode61 remove_diacritics 2)."""
    vault = resolve_vault(vault).resolve()
    target_db = ensure_index(vault, db_path=db_path)
    fts_query = _build_fts_query(query, expand_morph=expand_morph, glossary=glossary)
    if not fts_query:
        return []

    where_clauses: list[str] = ["docs_fts MATCH ?"]
    base_params: list[Any] = []
    if type_filter.strip():
        where_clauses.append("LOWER(d.type) = LOWER(?)")
        base_params.append(type_filter.strip())
    if layer_filter.strip():
        where_clauses.append("LOWER(d.layer) = LOWER(?)")
        base_params.append(layer_filter.strip())
    if kind in ("note", "section"):
        where_clauses.append("d.kind = ?")
        base_params.append(kind)
    if not include_expired:
        where_clauses.append("(d.valid_to = '' OR d.valid_to IS NULL)")
    if not include_superseded:
        where_clauses.append("(d.superseded_by = '' OR d.superseded_by IS NULL)")

    where_sql = " AND ".join(where_clauses)
    # bm25() é negativo (mais negativo = melhor): multiplicar por fator < 1 rebaixa o tipo na ordenação.
    priors = type_priors_for(query) if apply_type_priors else {}
    case_sql = "1.0"
    case_params: list[Any] = []
    if priors:
        case_sql = "CASE d.type " + " ".join("WHEN ? THEN ?" for _ in priors) + " ELSE 1.0 END"
        for t, f in priors.items():
            case_params.extend([t, f])
    # Pesos BM25 por coluna: stem=6.0, title=5.0, heading_path=3.0, tags=3.0, search_text=1.0
    sql = f"""
        SELECT
            d.doc_id, d.stem, d.rel, d.kind, d.section_index, d.heading_path,
            d.title, d.type, d.layer, d.status, d.trust, d.weight, d.confidence,
            d.updated, d.valid_from, d.valid_to, d.superseded_by, d.derived, d.tags,
            d.token_count, d.content,
            bm25(docs_fts, 6.0, 5.0, 3.0, 3.0, 1.0) AS raw_bm25,
            bm25(docs_fts, 6.0, 5.0, 3.0, 3.0, 1.0) * ({case_sql}) AS ranked_bm25
        FROM docs_fts
        JOIN docs d ON d.doc_id = docs_fts.rowid
        WHERE {where_sql}
        ORDER BY ranked_bm25 ASC, ABS(d.weight) * d.confidence DESC, d.stem ASC
        LIMIT ?
    """

    conn = sqlite3.connect(str(target_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, [*case_params, fts_query, *base_params, limit]).fetchall()
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    for r in rows:
        raw_bm25 = float(r["raw_bm25"])
        # No SQLite FTS5, bm25() é negativo (mais negativo = mais relevante); convertemos para positivo > 0
        bm25_pos = round(max(0.001, -raw_bm25), 4)
        results.append({
            "doc_id": int(r["doc_id"]),
            "id": r["stem"],
            "rel": r["rel"],
            "kind": r["kind"],
            "section_index": int(r["section_index"]),
            "heading_path": r["heading_path"],
            "title": r["title"],
            "type": r["type"],
            "layer": r["layer"],
            "status": r["status"],
            "trust": r["trust"],
            "weight": float(r["weight"]),
            "confidence": float(r["confidence"]),
            "updated": r["updated"],
            "valid_from": r["valid_from"],
            "valid_to": r["valid_to"],
            "superseded_by": r["superseded_by"],
            "derived": bool(r["derived"]),
            "tags": r["tags"].split() if r["tags"] else [],
            "token_count": int(r["token_count"]),
            "content": r["content"],
            "bm25": bm25_pos,
        })
    return results


def get_index_stats(vault: Path | None = None, db_path: Path | None = None) -> dict[str, Any]:
    vault = resolve_vault(vault).resolve()
    target_db = ensure_index(vault, db_path=db_path)
    conn = sqlite3.connect(str(target_db))
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()
    return {
        "db_path": str(target_db),
        "schema_version": meta.get("schema_version", ""),
        "vault_signature": meta.get("vault_signature", ""),
        "notes": int(meta.get("note_count", 0)),
        "sections": int(meta.get("section_count", 0)),
        "edges": int(meta.get("edge_count", 0)),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Índice derivado SQLite FTS5 do cofre Zaedro_Brain.")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rebuild", help="Reconstrói o índice FTS5 a partir das notas do cofre")
    sub.add_parser("stats", help="Mostra estatísticas do índice FTS5")
    s = sub.add_parser("search", help="Busca BM25 no índice FTS5")
    s.add_argument("query", help="Consulta de busca")
    s.add_argument("--type", dest="type_filter", default="")
    s.add_argument("--layer", dest="layer_filter", default="")
    s.add_argument("--kind", choices=["all", "note", "section"], default="all")
    s.add_argument("--limit", type=int, default=10)
    return parser


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = resolve_vault(args.vault)
    if args.cmd == "rebuild":
        stats = rebuild_index(vault)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    elif args.cmd == "stats":
        stats = get_index_stats(vault)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    elif args.cmd == "search":
        hits = search_bm25(
            args.query,
            vault=vault,
            type_filter=args.type_filter,
            layer_filter=args.layer_filter,
            kind=args.kind,
            limit=args.limit,
        )
        summary = [
            {"id": h["id"], "kind": h["kind"], "heading_path": h["heading_path"], "type": h["type"], "bm25": h["bm25"]}
            for h in hits
        ]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
