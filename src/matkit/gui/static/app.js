/* matkit GUI — 表示専用。値・単位・適合条件を計算しない。
   すべての文字列は textContent で入れる（原本由来のテキストを HTML として解釈しない）。 */

const TOKEN = document.querySelector('meta[name="matkit-token"]').content;

const PROPERTY_LABELS = {
  density: "密度",
  youngs_modulus: "ヤング率",
  shear_modulus: "せん断弾性率",
  bulk_modulus: "体積弾性率",
  poisson_ratio: "ポアソン比",
  thermal_expansion: "線膨張係数",
  thermal_conductivity: "熱伝導率",
  specific_heat: "比熱",
  yield_strength: "降伏応力",
  proof_stress_0_2: "0.2% 耐力",
  tensile_strength: "引張強度",
  melting_point: "融点",
  max_service_temperature: "最高使用温度",
};

const VALUE_BASIS = ["measured", "calculated", "estimated", "unknown"];
const KIND_LABELS = {
  url: "URL",
  html: "HTML",
  api: "API",
  pdf: "PDF",
  excel: "Excel",
  csv: "CSV",
  file: "手元のファイル",
  other: "その他",
};
const STATUS_LABELS = {
  candidate: "候補",
  deferred: "保留",
  rejected: "不採用",
};
const SOURCE_STATUS_LABELS = {
  adopted: "採用済み（実装あり）",
  candidate: "採用候補",
  deferred: "保留",
  rejected: "不採用",
  unassessed: "未評価",
};
const VALUE_BASIS_LABELS = {
  measured: "実測",
  calculated: "計算",
  estimated: "推定",
  unknown: "不明",
};

const state = {
  meta: null,
  documents: [],
  current: null,
  materials: null,
  materialFilter: null,
  profile: null,
  revision: 0,
};

/* ---------- 小道具 ---------- */

const $ = (id) => document.getElementById(id);

function el(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  if (options.class) node.className = options.class;
  if (options.text !== undefined) node.textContent = String(options.text);
  if (options.attrs) {
    for (const [key, value] of Object.entries(options.attrs)) {
      if (value !== null && value !== undefined) node.setAttribute(key, String(value));
    }
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.append(child);
  }
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "X-Matkit-Token": TOKEN,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok || !payload || payload.ok === false) {
    const first = payload && payload.errors && payload.errors[0];
    const message = first ? `${first.code}: ${first.message}` : `HTTP ${response.status}`;
    const hint = first && first.hint ? `（${first.hint}）` : "";
    throw new Error(message + hint);
  }
  return payload.data;
}

function quantity(record) {
  if (!record) return "—";
  const values = record.values && record.values.length ? record.values.join(" – ") : "—";
  const unit = record.unit ? ` ${record.unit}` : "";
  const qualifier = record.qualifier && record.qualifier !== "exact" ? ` (${record.qualifier})` : "";
  return values + unit + qualifier;
}

function conditions(record) {
  if (!record.conditions || !record.conditions.length) return "—";
  return record.conditions.map((c) => c.text || quantity(c.quantity)).join(" / ");
}

function pairs(dict) {
  if (!dict || !Object.keys(dict).length) return null;
  return Object.entries(dict)
    .map(([key, value]) => `${key}: ${value}`)
    .join("\n");
}

function label(key, fallback) {
  if (!key) return fallback || "（未対応）";
  return PROPERTY_LABELS[key] || key;
}

function dl(entries) {
  const list = el("dl");
  for (const [term, value] of entries) {
    if (value === null || value === undefined || value === "") continue;
    const cell = el("dd");
    for (const line of String(value).split("\n")) {
      const row = el("div");
      const [name, ...rest] = line.split(/:\s/);
      if (rest.length && name.length <= 28) {
        row.append(el("span", { class: "muted", text: `${name}: ` }));
        row.append(document.createTextNode(rest.join(": ")));
      } else {
        row.append(document.createTextNode(line));
      }
      cell.append(row);
    }
    list.append(el("dt", { text: term }), cell);
  }
  return list;
}

/* ---------- 共通ヘッダー ---------- */

function renderStatus() {
  if (!state.meta) return;
  $("chip-store").textContent = `store: ${state.meta.store_root}`;
  $("chip-offline").textContent =
    state.meta.network === "disabled" ? "offline: 常時（通信しない）" : `offline: ${state.meta.offline ? "on" : "off"}`;
  $("chip-unit").textContent = "unit: 未確認";
}

function showView(name) {
  for (const button of document.querySelectorAll(".tabs button")) {
    button.setAttribute("aria-selected", String(button.dataset.view === name));
  }
  for (const section of document.querySelectorAll(".view")) {
    section.hidden = section.id !== `view-${name}`;
  }
  if (name === "sources" && !$("source-rows").childElementCount) loadSources();
  if (name === "materials" && !$("material-rows").childElementCount) loadMaterials();
  if (name === "agents" && !$("agent-skill-rows").childElementCount) loadAgents();
  if (name === "profile" && !$("profile-select").options.length) loadProfiles();
  if (name === "env") loadEnv();
}


/* ---------- 材料 ---------- */

function propertySummary(bucket) {
  if (!bucket || !bucket.total) return "—";
  return bucket.derived ? `${bucket.total}（導出 ${bucket.derived}）` : `${bucket.total}`;
}

async function loadMaterials() {
  const data = await api("/api/materials");
  state.materials = data.materials;
  $("materials-note").textContent = data.note || "";
  const rows = $("material-rows");
  rows.replaceChildren();
  for (const material of data.materials) {
    const documents = material.documents.length
      ? `${material.documents.length} 文書（${material.documents
          .map((doc) => `${doc.properties} 値/${doc.correlations} 相関式`)
          .join(", ")}）`
      : "文書なし";
    const required = el("td");
    const list = el("div", { class: "req-grid" });
    for (const [key, bucket] of Object.entries(material.required_properties)) {
      list.append(
        el("span", {
          class: bucket.total ? "req has" : "req",
          text: `${label(key)}: ${propertySummary(bucket)}`,
          attrs: {
            title: bucket.total
              ? `${key} の抽出・評価件数（適合判定ではない）`
              : `${key} の値はまだ無い`,
          },
        })
      );
    }
    required.append(list);
    if (Object.keys(material.properties).some((key) => !material.required_properties[key])) {
      const extra = Object.keys(material.properties).filter(
        (key) => !material.required_properties[key]
      );
      required.append(el("div", { class: "muted", text: `その他: ${extra.map((k) => label(k)).join(", ")}` }));
    }

    const links = el("td");
    if (material.sources.length) {
      links.append(el("div", { text: `文書の収集元: ${material.sources.join(", ")}` }));
    }
    for (const link of material.links) {
      links.append(
        el("div", { class: "muted" }, [
          el("span", { class: "tag", text: link.source || "?" }),
          el("span", { text: ` ${link.kind || ""}` }),
          link.verified ? el("span", { class: "tag", text: "取得確認済み" }) : null,
          el("div", { text: link.url || "" }),
        ])
      );
    }
    if (material.profiles.length) {
      links.append(el("div", { class: "muted", text: `調査設定: ${material.profiles.join(", ")}` }));
    }
    if (!material.links.length && !material.sources.length) {
      links.append(el("div", { class: "muted", text: "リンクなし" }));
    }

    const action = el("button", {
      text: "この材料で調査",
      attrs: { type: "button" },
    });
    action.addEventListener("click", async () => {
      state.materialFilter = material.key;
      await loadDocuments();
      showView("study");
    });

    rows.append(
      el("tr", {}, [
        el("td", {}, [
          el("div", { text: material.name }),
          el("div", { class: "muted", text: material.key }),
          material.catalogued ? el("span", { class: "tag", text: "カタログ" }) : null,
        ]),
        el("td", {
          text:
            [material.uns, ...(material.grades || [])].filter(Boolean).join(" / ") || "—",
        }),
        el("td", { text: documents }),
        required,
        el("td", { text: String(material.correlations) }),
        links,
        el("td", {}, [action]),
      ])
    );
  }
  applyMaterialFilter();
}

function applyMaterialFilter() {
  const needle = $("material-filter").value.trim().toLowerCase();
  for (const row of $("material-rows").querySelectorAll("tr")) {
    row.hidden = Boolean(needle) && !row.textContent.toLowerCase().includes(needle);
  }
}

/* ---------- ローカル記録 ---------- */

function renderLocalSources(records) {
  const rows = $("local-source-rows");
  rows.replaceChildren();
  if (!records.length) {
    rows.append(
      el("tr", {}, [
        el("td", {
          text: "まだ記録が無い（URL・API・PDF・Excel の候補を書き留められる）",
          attrs: { colspan: "6" },
        }),
      ])
    );
    return;
  }
  for (const record of records) {
    const remove = el("button", { text: "削除", attrs: { type: "button" } });
    remove.addEventListener("click", () => deleteLocalSource(record.id));
    rows.append(
      el("tr", {}, [
        el("td", { text: record.id }),
        el("td", { text: record.name }),
        el("td", {}, [el("span", { class: "tag", text: KIND_LABELS[record.kind] || record.kind })]),
        el("td", { text: STATUS_LABELS[record.status] || record.status }),
        el("td", {}, [
          el("div", { class: "muted", text: record.url || "URL なし" }),
          record.license ? el("div", { class: "muted", text: `ライセンス: ${record.license}` }) : null,
          ...(record.notes || []).map((note) => el("div", { text: note })),
        ]),
        el("td", {}, [remove]),
      ])
    );
  }
}

async function saveLocalSource(event) {
  event.preventDefault();
  const errorBox = $("local-error");
  const statusBox = $("local-status-text");
  errorBox.hidden = true;
  statusBox.textContent = "";
  const body = {
    schema_version: "0.1.0-draft",
    id: $("local-id").value.trim(),
    name: $("local-name").value.trim(),
    kind: $("local-kind").value,
    url: $("local-url").value.trim() || null,
    status: $("local-status").value,
    license: $("local-license").value.trim() || null,
    notes: $("local-notes")
      .value.split("\n")
      .map((line) => line.trim())
      .filter(Boolean),
  };
  try {
    const data = await api("/api/sources/local", { method: "POST", body: JSON.stringify(body) });
    statusBox.textContent = data.note;
    await loadSources();
    $("local-id").value = "";
    $("local-name").value = "";
    $("local-url").value = "";
    $("local-license").value = "";
    $("local-notes").value = "";
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.hidden = false;
  }
}

async function deleteLocalSource(id) {
  const errorBox = $("local-error");
  errorBox.hidden = true;
  try {
    await api(`/api/sources/local/${encodeURIComponent(id)}`, { method: "DELETE" });
    await loadSources();
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.hidden = false;
  }
}

/* ---------- AI エージェント ---------- */

async function loadAgents() {
  const data = await api("/api/agents");

  const skills = $("agent-skill-rows");
  skills.replaceChildren();
  for (const skill of data.skills) {
    skills.append(
      el("tr", {}, [
        el("td", { text: skill.name }),
        el("td", { text: skill.description || "—" }),
        el("td", { text: skill.path }),
      ])
    );
  }
  if (!data.skills.length) {
    skills.append(el("tr", {}, [el("td", { text: "同梱の手順書が見つからない", attrs: { colspan: "3" } })]));
  }

  const extractors = $("agent-extractor-rows");
  extractors.replaceChildren();
  for (const item of data.extractors) {
    extractors.append(
      el("tr", {}, [
        el("td", { text: item.id }),
        el("td", { text: String(item.documents) }),
        el("td", { text: String(item.records) }),
      ])
    );
  }
  if (!data.extractors.length) {
    extractors.append(el("tr", {}, [el("td", { text: "まだ抽出結果が無い", attrs: { colspan: "3" } })]));
  }

  const commands = $("agent-commands");
  commands.replaceChildren();
  for (const command of data.cli.commands) {
    commands.append(el("span", { class: "tag", text: `matkit ${command}` }));
  }
  $("agent-envelope").textContent = `JSON エンベロープ: ${data.cli.json_envelope}`;

  const exits = $("agent-exit-rows");
  exits.replaceChildren();
  for (const item of data.cli.exit_codes) {
    exits.append(el("tr", {}, [el("td", { text: String(item.code) }), el("td", { text: item.meaning })]));
  }

  const implemented = $("agent-implemented-rows");
  implemented.replaceChildren();
  for (const [key, value] of Object.entries(data.implemented)) {
    implemented.append(
      el("tr", {}, [
        el("td", { text: key }),
        el("td", {}, [el("span", { class: value ? "tag ok-tag" : "tag", text: value ? "あり" : "未実装" })]),
      ])
    );
  }

  const limits = $("agent-limits");
  limits.replaceChildren();
  for (const limit of data.limits) limits.append(el("li", { text: limit }));
}

/* ---------- 調査 ---------- */


async function loadDocuments() {
  const data = await api("/api/documents");
  state.documents = data.documents;
  const allowed = state.materialFilter
    ? new Set((state.materials || []).find((m) => m.key === state.materialFilter)?.documents.map((d) => d.id) || [])
    : null;
  const visible = allowed ? state.documents.filter((entry) => allowed.has(entry.id)) : state.documents;
  const select = $("document-select");
  select.replaceChildren();
  if (!visible.length) {
    const text = state.materialFilter
      ? "この材料の材料文書はまだ無い（収集元のリンクと調査設定だけがある）"
      : "材料文書がありません（matkit extract --out か python -m matkit.demo で作成）";
    select.append(el("option", { text, attrs: { value: "" } }));
    state.current = null;
    $("property-rows").replaceChildren();
    $("correlation-rows").replaceChildren();
    $("document-summary").replaceChildren();
    $("detail").replaceChildren(
      el("p", { class: "empty", text: "文書がないため表示できる内容がない。" })
    );
    return;
  }
  for (const entry of visible) {
    const name = entry.material ? entry.material.name : "（読めない文書）";
    select.append(
      el("option", {
        text: `${name} — ${entry.path}`,
        attrs: { value: entry.id },
      })
    );
  }
  select.value = visible[0].id;
  await openDocument(visible[0].id);
}

async function openDocument(id) {
  try {
    const data = await api(`/api/documents/${encodeURIComponent(id)}`);
    state.current = data;
    renderDocument();
  } catch (error) {
    $("study-notice").textContent = `この文書を開けない: ${error.message}`;
    $("property-rows").replaceChildren();
    $("correlation-rows").replaceChildren();
    $("detail").replaceChildren(el("p", { class: "empty", text: "文書を開けないため表示できる内容がない。" }));
  }
}

function renderDocument() {
  const { document: doc, raws, path, sha256 } = state.current;
  const report = doc.report;
  const summary = $("document-summary");
  summary.replaceChildren(
    dl([
      ["材料", doc.material.name],
      ["キー", doc.material.key],
      ["規格・グレード", [doc.material.standard, doc.material.grade].filter(Boolean).join(" ")],
      ["スキーマ", doc.schema_version],
      ["更新", doc.updated_at],
      ["ファイル", path],
      ["SHA-256", sha256],
      [
        "検査",
        report
          ? `${report.errors} error / ${report.warnings} warning / ${report.infos} info`
          : "未実行",
      ],
      ["Coverage", "未実装（状態の判定は行わない）"],
      ["材料フィルタ", state.materialFilter || "なし（全材料）"],
    ])
  );

  $("study-notice").textContent =
    "原値・正規化値・条件・出典をそのまま表示する。値の適合判定（Coverage）と比較は未実装。";

  const rows = $("property-rows");
  rows.replaceChildren();
  for (const record of doc.properties) {
    const derived = record.derivation ? "導出値" : null;
    const row = el("tr", { attrs: { tabindex: "0" } }, [
      el("td", {}, [
        el("div", { text: label(record.property, record.name_raw) }),
        el("div", { class: "muted", text: record.name_raw }),
      ]),
      el("td", { text: quantity(record.value) }),
      el("td", { text: record.normalized ? quantity(record.normalized) : (record.normalization_error ? `エラー: ${record.normalization_error.code}` : "—") }),
      el("td", { text: conditions(record) }),
      el("td", {}, [el("span", { class: derived ? "tag derived" : "tag", text: derived || "抽出値" })]),
    ]);
    row.addEventListener("click", () => selectProperty(record, row, raws));
    row.setAttribute("aria-current", "false");
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectProperty(record, row, raws);
      }
    });
    rows.append(row);
  }
  if (!doc.properties.length) {
    rows.append(el("tr", {}, [el("td", { text: "物性値はまだ無い（相関式のみの文書）", attrs: { colspan: "5" } })]));
  }

  const correlations = $("correlation-rows");
  correlations.replaceChildren();
  for (const correlation of doc.correlations) {
    correlations.append(
      el("tr", {}, [
        el("td", {}, [
          el("div", { text: `${label(correlation.property, correlation.name_raw)} ${correlation.name_raw}` }),
          el("div", { class: "muted", text: correlation.variant && Object.keys(correlation.variant).length ? JSON.stringify(correlation.variant) : "" }),
        ]),
        el("td", { text: correlation.unit || correlation.unit_raw || "—" }),
        el("td", { text: correlation.equation_range ? `${correlation.equation_range.low ?? "?"}–${correlation.equation_range.high ?? "?"} K` : "—" }),
        el("td", { text: correlation.curve_fit_error || "—" }),
        el("td", { text: correlation.form ? correlation.form : `評価しない（${correlation.form_reason || "理由不明"}）` }),
      ])
    );
  }
  if (!doc.correlations.length) {
    correlations.append(el("tr", {}, [el("td", { text: "相関式は無い", attrs: { colspan: "5" } })]));
  }

  $("detail").replaceChildren(el("p", { class: "empty", text: "物性を選ぶと、出典と抽出箇所を表示する。" }));
  applyFilter();
}

function selectProperty(record, row, raws) {
  for (const other of $("property-rows").querySelectorAll("tr")) {
    other.removeAttribute("aria-selected");
    other.setAttribute("aria-current", "false");
  }
  row.setAttribute("aria-selected", "true");
  row.setAttribute("aria-current", "true");

  const provenance = record.provenance || {};
  const locator = provenance.locator || {};
  const rawInfo = raws && provenance.raw_id ? raws[provenance.raw_id] : null;
  const issues = (record.validation && record.validation.issues) || [];

  const detail = $("detail");
  detail.replaceChildren(
    el("h2", { text: record.name_raw }),
    el("p", {}, [
      el("span", { class: record.derivation ? "tag derived" : "tag", text: record.derivation ? "導出値" : "抽出値" }),
      el("span", { class: "tag", text: `status: ${record.status}` }),
    ]),
    dl([
      ["物性キー", record.property || "未対応（unit の物性表に無い）"],
      ["原値", record.raw_text],
      ["正規化", record.normalized ? quantity(record.normalized) : "—"],
      ["正規化の要求", record.normalized ? pairs(record.normalized.request) : null],
      ["正規化エラー", record.normalization_error ? `${record.normalization_error.code}: ${record.normalization_error.message}` : null],
      ["条件", conditions(record)],
      ["適用範囲", pairs(record.applicability)],
      ["収集元", provenance.source_id],
      ["出典 URL", provenance.url],
      ["取得日時", provenance.retrieved_at],
      ["原本", provenance.raw_id],
      ["原本 SHA-256", provenance.raw_sha256],
      ["原本の保存", rawInfo ? (rawInfo.present ? "ストアにある" : "ストアに無い（未照合）") : null],
      ["ライセンス", provenance.license ? `${provenance.license.id}${provenance.license.attribution ? ` / ${provenance.license.attribution}` : ""}` : null],
      ["抽出器", provenance.extractor],
      ["抽出箇所", `${locator.kind || "—"}${locator.detail ? ` — ${pairs(locator.detail)}` : ""}`],
      ["引用", provenance.citation],
    ])
  );

  if (record.derivation) {
    detail.append(
      el("h2", { text: "導出の記録" }),
      dl([
        ["種別", record.derivation.kind],
        ["相関式", record.derivation.correlation_id],
        ["温度 (K)", record.derivation.temperature_k],
        ["適合誤差", record.derivation.curve_fit_error],
        ["丸め", record.derivation.rounding],
      ]),
      el("p", { class: "muted", text: "測定値ではない。適合誤差と温度を添えて報告する。" })
    );
  }

  if (locator.excerpt) {
    detail.append(el("h2", { text: "原本の抜粋" }), el("div", { class: "excerpt", text: locator.excerpt }));
  }

  const validation = record.validation;
  if (issues.length) {
    const list = el("ul", { class: "issues" });
    for (const issue of issues) {
      list.append(
        el("li", {}, [
          el("span", { class: `sev-${issue.severity}`, text: `[${issue.severity}] ${issue.code}` }),
          el("div", { text: issue.message }),
          issue.hint ? el("div", { class: "muted", text: issue.hint }) : null,
        ])
      );
    }
    detail.append(el("h2", { text: "検査結果" }), list);
  } else if (validation && validation.checked_at) {
    detail.append(
      el("h2", { text: "検査結果" }),
      el("p", { class: "ok", text: `検査済み（この物性値に指摘は無い）: ${validation.checked_at}` })
    );
  } else {
    detail.append(el("p", { class: "muted", text: "検査記録が無い（check を実行していない）。" }));
  }

  if (record.notes && record.notes.length) {
    const list = el("ul", { class: "notes" });
    for (const note of record.notes) list.append(el("li", { text: note }));
    detail.append(el("h2", { text: "メモ" }), list);
  }
}

function applyFilter() {
  const needle = $("property-filter").value.trim().toLowerCase();
  for (const row of $("property-rows").querySelectorAll("tr")) {
    const text = row.textContent.toLowerCase();
    row.hidden = Boolean(needle) && !text.includes(needle);
  }
}

/* ---------- 資料・収集元 ---------- */

async function loadSources() {
  const data = await api("/api/sources");
  $("local-source-note").textContent = data.local_note || "";
  renderLocalSources(data.local || []);
  if (data.local_unreadable) {
    $("local-error").textContent = data.local_unreadable;
    $("local-error").hidden = false;
  }
  const rows = $("source-rows");
  rows.replaceChildren();
  for (const source of data.declared) {
    const decision = source.decision || {};
    const reasons = [];
    if (decision.verdict) reasons.push(decision.verdict);
    for (const reason of decision.reasons || []) reasons.push(reason);
    for (const evidence of decision.evidence || []) reasons.push(`根拠: ${evidence}`);
    const reasonCell = el("td");
    for (const text of reasons) reasonCell.append(el("div", { text }));
    if (source.requirements && source.requirements.env && source.requirements.env.length) {
      reasonCell.append(el("div", { class: "muted", text: `必要: ${source.requirements.env.join(", ")}` }));
    }
    if (source.decision && source.decision.date) {
      reasonCell.append(el("div", { class: "muted", text: `判定日: ${source.decision.date}` }));
    }
    rows.append(
      el("tr", {}, [
        el("td", {}, [
          el("div", { text: source.name || source.id }),
          el("div", { class: "muted", text: source.id }),
        ]),
        el("td", {}, [el("span", { class: "tag", text: source.route || "other" })]),
        el("td", {
          text: source.fetch_enabled ? "取得可（実装済み）" : "取得不可（未実装）",
        }),
        el("td", {}, [
          el("span", {
            class: "tag",
            text: SOURCE_STATUS_LABELS[source.status] || source.status,
          }),
        ]),
        el("td", {}, [
          el("div", { text: source.coverage || "—" }),
          el("div", { class: "muted", text: source.license ? `ライセンス: ${source.license.id}` : "" }),
        ]),
        reasonCell,
      ])
    );
  }
}

/* ---------- 調査設定 ---------- */

function requirementRow(requirement = {}) {
  const row = el("div", { class: "requirement" });
  const propertySelect = el("select");
  const keys = Object.keys(PROPERTY_LABELS);
  for (const key of keys) {
    propertySelect.append(el("option", { text: `${label(key)} (${key})`, attrs: { value: key } }));
  }
  const other = el("option", { text: "その他のキー", attrs: { value: "__other__" } });
  propertySelect.append(other);
  const custom = el("input", { attrs: { placeholder: "unit の物性キー" } });
  custom.hidden = true;
  if (requirement.property && !keys.includes(requirement.property)) {
    propertySelect.value = "__other__";
    custom.hidden = false;
    custom.value = requirement.property;
  } else if (requirement.property) {
    propertySelect.value = requirement.property;
  }
  propertySelect.addEventListener("change", () => {
    custom.hidden = propertySelect.value !== "__other__";
  });

  const temperature = requirement.temperature || { kind: "none" };
  const kind = el("select");
  for (const [value, text] of [
    ["none", "指定しない"],
    ["point", "点"],
    ["range", "範囲"],
  ]) {
    kind.append(el("option", { text, attrs: { value } }));
  }
  kind.value = temperature.kind || "none";

  const value = el("input", { attrs: { placeholder: "20", value: temperature.value ?? "" } });
  const low = el("input", { attrs: { placeholder: "下限", value: temperature.low ?? "" } });
  const high = el("input", { attrs: { placeholder: "上限", value: temperature.high ?? "" } });
  const unit = el("input", { attrs: { placeholder: "°C / K", value: temperature.unit ?? "" } });

  const syncKind = () => {
    const current = kind.value;
    value.hidden = current !== "point";
    low.hidden = current !== "range";
    high.hidden = current !== "range";
    unit.hidden = current === "none";
  };
  kind.addEventListener("change", syncKind);
  syncKind();

  const basis = el("div", { class: "basis" });
  const allowed = requirement.allowed_value_basis || ["measured"];
  for (const key of VALUE_BASIS) {
    const checkbox = el("input", { attrs: { type: "checkbox", value: key } });
    checkbox.checked = allowed.includes(key);
    basis.append(el("label", {}, [checkbox, el("span", { text: VALUE_BASIS_LABELS[key] })]));
  }

  const remove = el("button", { text: "削除", attrs: { type: "button" } });
  remove.addEventListener("click", () => row.remove());

  row.append(
    el("label", {}, [el("span", { text: "物性" }), propertySelect, custom]),
    el("label", {}, [el("span", { text: "温度" }), kind]),
    el("label", {}, [el("span", { text: "値" }), value, low, high]),
    el("label", {}, [el("span", { text: "単位" }), unit]),
    el("label", {}, [el("span", { text: "許容する値種別" }), basis]),
    remove
  );

  row.readRequirement = () => {
    const result = {
      property: propertySelect.value === "__other__" ? custom.value.trim() : propertySelect.value,
      allowed_value_basis: [...basis.querySelectorAll("input:checked")].map((c) => c.value),
    };
    const temperatureOut = { kind: kind.value };
    if (kind.value === "point") {
      temperatureOut.value = value.value.trim();
      temperatureOut.unit = unit.value.trim();
    } else if (kind.value === "range") {
      temperatureOut.low = low.value.trim();
      temperatureOut.high = high.value.trim();
      temperatureOut.unit = unit.value.trim();
    }
    result.temperature = temperatureOut;
    return result;
  };
  return row;
}

function renderProfileForm(profile) {
  state.profile = profile;
  state.revision = profile ? profile.revision : 0;
  const material = (profile && profile.material) || {};
  $("profile-id").value = profile ? profile.profile_id : "";
  $("profile-id").readOnly = Boolean(profile);
  $("profile-title-input").value = (profile && profile.title) || "";
  $("material-key").value = material.key || "";
  $("material-standard").value = material.standard || "";
  $("material-grade").value = material.grade || "";
  const rows = $("requirement-rows");
  rows.replaceChildren();
  const requirements = (profile && profile.requirements) || [];
  for (const requirement of requirements) rows.append(requirementRow(requirement));
  $("profile-revision").textContent = profile
    ? `revision ${profile.revision}（保存すると ${profile.revision + 1}）`
    : "新規（revision 1）";
  $("profile-error").hidden = true;
}

async function loadProfiles() {
  const data = await api("/api/profiles");
  const select = $("profile-select");
  select.replaceChildren(el("option", { text: "新規プロファイル", attrs: { value: "" } }));
  for (const profile of data.profiles) {
    const text = profile.invalid
      ? `${profile.profile_id}（読み込み不可）`
      : `${profile.title || profile.profile_id} (revision ${profile.revision})`;
    select.append(el("option", { text, attrs: { value: profile.profile_id } }));
  }
  select.value = "";
  renderProfileForm(null);
}

async function loadProfile(profileId) {
  if (!profileId) {
    renderProfileForm(null);
    return;
  }
  try {
    const data = await api(`/api/profiles/${encodeURIComponent(profileId)}`);
    renderProfileForm(data.profile);
  } catch (error) {
    $("profile-error").textContent = error.message;
    $("profile-error").hidden = false;
  }
}

async function saveProfile(event) {
  event.preventDefault();
  const errorBox = $("profile-error");
  const savedBox = $("profile-saved");
  errorBox.hidden = true;
  savedBox.hidden = true;

  const requirements = [...$("requirement-rows").children].map((row) => row.readRequirement());
  const body = {
    schema_version: "0.1.0-draft",
    profile_id: $("profile-id").value.trim(),
    revision: state.profile ? state.profile.revision + 1 : 1,
    title: $("profile-title-input").value.trim() || null,
    material: {
      key: $("material-key").value.trim() || null,
      standard: $("material-standard").value.trim() || null,
      grade: $("material-grade").value.trim() || null,
    },
    requirements,
  };
  try {
    const data = await api(`/api/profiles/${encodeURIComponent(body.profile_id)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
    await loadProfiles();
    $("profile-select").value = body.profile_id;
    await loadProfile(body.profile_id);
    savedBox.textContent = `保存した: ${data.path}（revision ${data.profile.revision}）`;
    savedBox.hidden = false;
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.hidden = false;
  }
}

/* ---------- 環境設定 ---------- */

async function loadEnv() {
  const data = await api("/api/settings");
  const rows = $("env-rows");
  rows.replaceChildren();
  const entries = [
    ["ストア", data.store_root, data.sources.store],
    ["オフライン設定", data.offline ? "on" : "off", data.sources.offline],
    ["GUI の通信", "行わない（常時）", "実装"],
    ["unit", data.unit_binary || "（PATH から自動）", data.sources.unit],
    ["連絡先", data.contact || "（未設定）", data.sources.contact],
    ["タイムアウト", `${data.timeout_s}s`, "既定値"],
    ["変更", data.editable ? "可" : "不可（表示のみ）", "—"],
  ];
  for (const [name, value, source] of entries) {
    rows.append(el("tr", {}, [el("td", { text: name }), el("td", { text: value }), el("td", { text: source })]));
  }
  if (data.note) rows.append(el("tr", {}, [el("td", { text: "注記" }), el("td", { text: data.note, attrs: { colspan: "2" } })]));
}

async function checkUnit() {
  const box = $("unit-result");
  box.hidden = false;
  box.textContent = "確認中…";
  try {
    const data = await api("/api/unit/check", { method: "POST" });
    if (!data.ok) {
      box.textContent = `未確認: ${data.error.code}: ${data.error.message}${data.error.hint ? `\n${data.error.hint}` : ""}`;
      $("chip-unit").textContent = "unit: 利用不可";
      return;
    }
    $("chip-unit").textContent = `unit: ${data.properties.length} 物性`;
    const lines = [
      `path: ${data.path}`,
      `catalog_sha256: ${data.catalog_sha256}`,
      "",
      ...data.properties.map((property) => `${property.key}: ${property.unit}`),
    ];
    box.textContent = lines.join("\n");
  } catch (error) {
    box.textContent = `失敗: ${error.message}`;
    $("chip-unit").textContent = "unit: 利用不可";
  }
}

/* ---------- 起動 ---------- */

async function main() {
  for (const button of document.querySelectorAll(".tabs button")) {
    button.addEventListener("click", () => showView(button.dataset.view));
  }
  $("document-select").addEventListener("change", (event) => openDocument(event.target.value));
  $("property-filter").addEventListener("input", applyFilter);
  $("material-filter").addEventListener("input", applyMaterialFilter);
  $("local-source-form").addEventListener("submit", saveLocalSource);
  $("local-reset").addEventListener("click", () => {
    for (const id of ["local-id", "local-name", "local-url", "local-license", "local-notes"]) {
      $(id).value = "";
    }
    $("local-error").hidden = true;
    $("local-status-text").textContent = "";
  });
  $("profile-select").addEventListener("change", (event) => loadProfile(event.target.value));
  $("add-requirement").addEventListener("click", () => $("requirement-rows").append(requirementRow()));
  $("profile-form").addEventListener("submit", saveProfile);
  $("unit-check").addEventListener("click", checkUnit);

  try {
    state.meta = await api("/api/meta");
    renderStatus();
    await loadDocuments();
  } catch (error) {
    $("study-notice").textContent = `読み込みに失敗した: ${error.message}`;
  }
}

main();
