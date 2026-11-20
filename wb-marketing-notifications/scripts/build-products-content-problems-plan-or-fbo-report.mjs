#!/usr/bin/env node
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const JAM_SUBSCRIPTIONS_PATH = path.join(ROOT, "config", "wb-jam-subscriptions.json");
const RECOMMENDATIONS_BY_JAM_TARIFF = new Map([
  ["Стандартный", false],
  ["Продвинутый", true],
  ["Премиальный", true],
]);
const OUT_INCOMPLETE_MD = path.join(ROOT, "Незаполненный контент по Артикулам.md");
const OUT_ALL_CONTENT_MD = path.join(ROOT, "Полный контент по Артикулам.md");
const BASKET_CACHE_PATH = path.join(ROOT, ".wb-basket-cache.json");
const INCOMPLETE_CONTENT_REPORT_TITLE = "Незаполненный контент по Артикулам";
const INCOMPLETE_CONTENT_MESSAGE_TITLE = `${INCOMPLETE_CONTENT_REPORT_TITLE} (Ежемесячный / 20 число месяца)`;
const REPORT_TZ = "Asia/Tbilisi";
const GENERATED_AT_TZ = "Europe/Moscow";
const ANALYZER_URL = "https://mcp.mpvibe.ru/mcp/analyzer";
const DESIGNS_CSV_URL =
  "https://docs.google.com/spreadsheets/d/1SNvaHyFSHy9I1rT24dDYsbGEIid5lndcdHEMhTXLjG4/export?format=csv&gid=373432525";
const BASKET_START = 1;
const BASKET_END = 120;
const BASKET_VOL_RANGES = [
  [143, "01"], [287, "02"], [431, "03"], [719, "04"], [1007, "05"],
  [1061, "06"], [1115, "07"], [1169, "08"], [1313, "09"], [1601, "10"],
  [1655, "11"], [1919, "12"], [2045, "13"], [2189, "14"], [2405, "15"],
  [2621, "16"], [2837, "17"], [3053, "18"], [3269, "19"], [3485, "20"],
  [3701, "21"], [3917, "22"], [4133, "23"], [4349, "24"], [4565, "25"],
  [4871, "26"], [5183, "27"], [5439, "28"], [5747, "29"], [6053, "30"],
  [6359, "31"], [6720, "32"], [7023, "33"], [7305, "34"], [7681, "35"],
  [8111, "36"], [8349, "37"], [8669, "38"], [9134, "39"], [9430, "40"],
  [9999, "41"],
];

function loadJamSubscriptions(reportDate) {
  const { accounts } = JSON.parse(fs.readFileSync(JAM_SUBSCRIPTIONS_PATH, "utf8"));
  const subscriptions = new Map();
  for (const account of accounts) {
    if (!Number.isSafeInteger(account.account_id) || subscriptions.has(account.account_id)) {
      throw new Error("Invalid or duplicate account_id in WB Jam subscriptions");
    }
    if (typeof account.tariff !== "string" || !account.tariff.trim() ||
        (account.valid_until_date !== undefined && !/^\d{4}-\d{2}-\d{2}$/.test(account.valid_until_date)) ||
        (account.recommendations_option_enabled !== undefined &&
         typeof account.recommendations_option_enabled !== "boolean")) {
      throw new Error("Invalid WB Jam subscription for account " + account.account_id);
    }
    const availability = account.valid_until_date && account.valid_until_date < reportDate
      ? null
      : account.recommendations_option_enabled === true ||
        (RECOMMENDATIONS_BY_JAM_TARIFF.get(account.tariff) ?? null);
    subscriptions.set(account.account_id, availability);
  }
  return subscriptions;
}

function isRecommendationProblem(card, accountIds, subscriptions) {
  if (card?.has_seller_recommendations === true) return false;
  if (accountIds.size !== 1) return null;
  const accountId = accountIds.values().next().value;
  return subscriptions.get(accountId) ?? null;
}

function readAnalyzerToken() {
  if (process.env.ABCAGE_ANALYZER_TOKEN) return process.env.ABCAGE_ANALYZER_TOKEN;
  const configPath = path.join(os.homedir(), ".codex", "config.toml");
  const text = fs.readFileSync(configPath, "utf8");
  const match = text.match(/ABCAGE_ANALYZER_TOKEN\s*=\s*"([^"]+)"/);
  if (!match) throw new Error("ABCAGE_ANALYZER_TOKEN not found");
  return match[1];
}

class McpSql {
  constructor() {
    const env = { ...process.env, ABCAGE_ANALYZER_TOKEN: readAnalyzerToken() };
    this.proc = spawn(
      NPX,
      [
        "-y",
        "mcp-remote",
        ANALYZER_URL,
        "--header",
        "Authorization: Bearer ${ABCAGE_ANALYZER_TOKEN}",
      ],
      { env, stdio: ["pipe", "pipe", "ignore"] },
    );
    this.nextId = 1;
    this.pending = new Map();
    this.rl = readline.createInterface({ input: this.proc.stdout });
    this.rl.on("line", (line) => {
      if (!line.trim().startsWith("{")) return;
      let data;
      try {
        data = JSON.parse(line);
      } catch {
        return;
      }
      if (!data.id || !this.pending.has(data.id)) return;
      const { resolve } = this.pending.get(data.id);
      this.pending.delete(data.id);
      resolve(data);
    });
  }

  async init() {
    await this.request("initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "codex", version: "1.0" },
    });
    this.notify("notifications/initialized", {});
  }

  request(method, params) {
    const id = this.nextId++;
    const payload = { jsonrpc: "2.0", id, method, params };
    const promise = new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`MCP response timeout for id ${id}`));
      }, 120_000);
      this.pending.set(id, {
        resolve: (data) => {
          clearTimeout(timeout);
          resolve(data);
        },
      });
    });
    this.proc.stdin.write(`${JSON.stringify(payload)}\n`);
    return promise;
  }

  notify(method, params) {
    this.proc.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method, params })}\n`);
  }

  async query(sql) {
    const data = await this.request("tools/call", {
      name: "sql__mysql_query",
      arguments: { sql },
    });
    const text = data?.result?.content?.[0]?.text || "";
    if (text.startsWith("Error:")) throw new Error(text);
    return JSON.parse(text);
  }

  close() {
    this.rl.close();
    this.proc.kill("SIGTERM");
  }
}

function isoDateOnly(value) {
  return String(value || "").slice(0, 10);
}

function monthStart(dateString) {
  const date = isoDateOnly(dateString);
  return date ? `${date.slice(0, 7)}-01` : "";
}

function nowIso() {
  return new Date().toISOString();
}

function formatMskDateTime(value) {
  const parts = new Intl.DateTimeFormat("ru-RU", {
    timeZone: GENERATED_AT_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(value));
  const byType = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${byType.day}.${byType.month}.${byType.year} ${byType.hour}:${byType.minute} МСК`;
}

function todayInTbilisi() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: REPORT_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const byType = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${byType.year}-${byType.month}-${byType.day}`;
}

function normalizeArticle(value) {
  const article = String(value || "").trim().replace(/\s+/g, "");
  return /^\d+$/.test(article) ? article : "";
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
      continue;
    }

    if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(cell);
      cell = "";
    } else if (ch === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else if (ch !== "\r") {
      cell += ch;
    }
  }

  if (cell.length || row.length) {
    row.push(cell);
    rows.push(row);
  }

  return rows;
}

async function fetchText(url) {
  const response = await fetch(url, { redirect: "follow" });
  if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
  return response.text();
}

function normalizeCabinet(value) {
  const text = String(value || "").trim();
  if (text === "ИП Карпачев") return "Паша 1";
  if (text === "ИП Сытин") return "Стас 1";
  return text || "";
}

function extractWbArticles(text) {
  const found = [];
  const re = /https?:\/\/www\.wildberries\.ru\/catalog\/(\d+)(?:\/|\b)/gi;
  let match;
  while ((match = re.exec(String(text || "")))) {
    found.push(match[1]);
  }
  return found;
}

function extractUrls(text) {
  return (String(text || "").match(/https?:\/\/[^\s,;]+/g) || []).map((url) =>
    url.replace(/[)\].,;]+$/, ""),
  );
}

async function loadDesigns() {
  const rows = parseCsv(await fetchText(DESIGNS_CSV_URL));
  const designLinksByArticle = new Map();
  const crmIdsByArticle = new Map();

  for (const row of rows.slice(1)) {
    const crmId = String(row[0] || "").trim();
    const articles = extractWbArticles(row[4]);
    const links = extractUrls(row[18]);
    if (!articles.length) continue;

    for (const article of articles) {
      if (crmId) {
        const crmBucket = crmIdsByArticle.get(article) || [];
        if (!crmBucket.includes(crmId)) crmBucket.push(crmId);
        crmIdsByArticle.set(article, crmBucket);
      }

      if (links.length) {
        const bucket = designLinksByArticle.get(article) || [];
        for (const link of links) {
          if (!bucket.includes(link)) bucket.push(link);
        }
        designLinksByArticle.set(article, bucket);
      }
    }
  }

  return { designLinksByArticle, crmIdsByArticle };
}

async function loadBaseArticlesFromMysql() {
  const db = new McpSql();
  try {
    await db.init();
    const stockDateRows = await db.query(`
      SELECT DATE(MAX(date)) AS stock_date
      FROM mp.mp_core__realtime_stocks_data
      WHERE mp COLLATE utf8mb4_unicode_ci = 'wb' COLLATE utf8mb4_unicode_ci;
    `);
    const stockDate = isoDateOnly(stockDateRows?.[0]?.stock_date) || todayInTbilisi();
    const planMonth = monthStart(stockDate);

    const rows = await db.query(`
      WITH fbo_by_sku AS (
        SELECT CAST(sku AS UNSIGNED) AS sku_num,
               account_id,
               SUM(COALESCE(fbo_real, 0)) AS fbo
        FROM mp.mp_core__realtime_stocks_data
        WHERE date = '${stockDate}'
          AND mp COLLATE utf8mb4_unicode_ci = 'wb' COLLATE utf8mb4_unicode_ci
          AND sku REGEXP '^[0-9]+$'
        GROUP BY sku_num, account_id
      ),
      plan_by_sku AS (
        SELECT CAST(card.sku AS UNSIGNED) AS sku_num,
               card.account_id,
               SUM(COALESCE(plan.correct_count, plan.planned_count, 0)) AS plan_qty
        FROM mp.wb_core__card card
        JOIN mp.mp_core__sales_plan plan
          ON plan.card_id = card.card_id
         AND plan.account_id = card.account_id
         AND plan.mp COLLATE utf8mb4_unicode_ci = 'wb' COLLATE utf8mb4_unicode_ci
         AND plan.planning_date = '${planMonth}'
        WHERE card.sku REGEXP '^[0-9]+$'
        GROUP BY sku_num, card.account_id
      ),
      by_account AS (
        SELECT sku_num, account_id, SUM(plan_qty) AS plan_qty, SUM(fbo) AS fbo
        FROM (
          SELECT sku_num, account_id, plan_qty, 0 AS fbo FROM plan_by_sku
          UNION ALL
          SELECT sku_num, account_id, 0 AS plan_qty, fbo FROM fbo_by_sku
        ) unioned
        GROUP BY sku_num, account_id
      ),
      article_totals AS (
        SELECT sku_num,
               SUM(plan_qty) AS plan_qty,
               SUM(fbo) AS fbo
        FROM by_account
        GROUP BY sku_num
        HAVING plan_qty > 10 OR fbo > 10
      )
      SELECT CAST(account_rows.sku_num AS CHAR) AS article,
             account_rows.account_id,
             COALESCE(account.account_name_alias, account.name) AS cabinet,
             account_rows.plan_qty,
             account_rows.fbo,
             article_totals.plan_qty AS total_plan_qty,
             article_totals.fbo AS total_fbo
      FROM by_account account_rows
      JOIN article_totals ON article_totals.sku_num = account_rows.sku_num
      LEFT JOIN mp.accounts account ON account.id = account_rows.account_id
      ORDER BY account_rows.sku_num, account_rows.fbo DESC, account_rows.plan_qty DESC, account_rows.account_id;
    `);

    const baseByArticle = new Map();
    const cabinetByArticle = new Map();
    const cabinetsByArticle = new Map();
    for (const row of rows) {
      const article = normalizeArticle(row.article);
      if (!article) continue;
      if (!baseByArticle.has(article)) {
        baseByArticle.set(article, {
          article,
          planQty: Number(row.total_plan_qty || 0),
          fbo: Number(row.total_fbo || 0),
          accountIds: new Set(),
        });
      }

      // Keep account identity separate from the display name, including unnamed accounts.
      baseByArticle.get(article).accountIds.add(Number(row.account_id) || null);
      const cabinet = normalizeCabinet(row.cabinet);
      if (!cabinet) continue;
      const cabinets = cabinetsByArticle.get(article) || [];
      if (!cabinets.includes(cabinet)) cabinets.push(cabinet);
      cabinetsByArticle.set(article, cabinets);
    }

    for (const [article, cabinets] of cabinetsByArticle.entries()) {
      cabinetByArticle.set(article, cabinets.join(", "));
    }

    return { stockDate, planMonth, baseByArticle, cabinetByArticle };
  } finally {
    db.close();
  }
}

async function fetchWithTimeout(url, timeoutMs = 2_000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function readBasketCache() {
  try {
    const entries = Object.entries(JSON.parse(fs.readFileSync(BASKET_CACHE_PATH, "utf8")));
    return new Map(entries.filter(([vol, suffix]) => /^\d+$/.test(vol) && /^\d{2}$/.test(String(suffix))));
  } catch {
    return new Map();
  }
}

function writeBasketCache(cache) {
  const sorted = Object.fromEntries([...cache.entries()].sort((a, b) => Number(a[0]) - Number(b[0])));
  fs.writeFileSync(BASKET_CACHE_PATH, `${JSON.stringify(sorted, null, 2)}\n`, "utf8");
}

const basketHostByVol = readBasketCache();
let basketCacheDirty = false;

function basketSuffixForVol(vol) {
  return BASKET_VOL_RANGES.find(([maxVol]) => vol <= maxVol)?.[1] || "";
}

function candidateBasketSuffixes(vol) {
  const suffixes = [];
  const add = (value) => {
    const num = Number(value);
    if (!Number.isInteger(num) || num < BASKET_START || num > BASKET_END) return;
    const suffix = String(num).padStart(2, "0");
    if (!suffixes.includes(suffix)) suffixes.push(suffix);
  };

  add(basketHostByVol.get(String(vol)));
  add(basketSuffixForVol(vol));
  for (const delta of [-1, 1, -2, 2]) add(Number(basketSuffixForVol(vol)) + delta);
  for (let host = BASKET_START; host <= BASKET_END; host += 1) add(host);
  return suffixes;
}

async function loadCardJson(article) {
  const nmId = Number(article);
  if (!Number.isInteger(nmId) || nmId <= 0) return null;
  const vol = Math.floor(nmId / 100000);
  const part = Math.floor(nmId / 1000);

  const tryHost = async (suffix) => {
    const url = `https://basket-${suffix}.wbbasket.ru/vol${vol}/part${part}/${nmId}/info/ru/card.json`;
    try {
      const response = await fetchWithTimeout(url);
      if (!response.ok) return null;
      const card = await response.json();
      return Number(card?.nm_id) === nmId ? card : null;
    } catch {
      return null;
    }
  };

  for (const suffix of candidateBasketSuffixes(vol)) {
    const card = await tryHost(suffix);
    if (card) {
      if (basketHostByVol.get(String(vol)) !== suffix) {
        basketHostByVol.set(String(vol), suffix);
        basketCacheDirty = true;
      }
      return card;
    }
  }

  return null;
}

async function mapLimit(items, limit, mapper) {
  const result = new Array(items.length);
  let index = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (index < items.length) {
      const current = index;
      index += 1;
      result[current] = await mapper(items[current], current);
    }
  });
  await Promise.all(workers);
  return result;
}

async function loadCardsByArticle(articles) {
  const entries = await mapLimit(articles, 8, async (article, index) => {
    if ((index + 1) % 20 === 0 || index === articles.length - 1) {
      process.stderr.write(`WB card.json: ${index + 1}/${articles.length}\n`);
    }
    return [article, await loadCardJson(article)];
  });
  if (basketCacheDirty) writeBasketCache(basketHostByVol);
  return new Map(entries);
}

function buildContentRowsFromOpenWb(baseByArticle, cardsByArticle, subscriptions) {
  return [...baseByArticle.values()]
    .sort((a, b) => Number(a.article) - Number(b.article))
    .map((item) => {
      const card = cardsByArticle.get(item.article);
      return {
        article: item.article,
        nm_id: item.article,
        product_name: String(card?.imt_name || card?.slug || "").trim(),
        category_name: String(card?.subj_name || "").trim(),
        stock_value: item.fbo,
        recommendation_problem: isRecommendationProblem(card, item.accountIds, subscriptions),
        has_rich: card?.has_rich === true ? 1 : 0,
        has_video: card?.media?.has_video === true ? 1 : 0,
        sort_index: 0,
        cabinet: "",
      };
    });
}

function filterProblemRows(rows) {
  return rows.filter((row) =>
    row.recommendation_problem === true ||
    Number(row.has_rich) === 0 ||
    Number(row.has_video) !== 1,
  );
}

function mdEscape(value) {
  return String(value ?? "")
    .replace(/\r?\n/g, " ")
    .replace(/\|/g, "\\|")
    .trim();
}

function valueOrDash(value) {
  const text = mdEscape(value);
  return text || "-";
}

function articleLink(article) {
  return `[${article}](https://www.wildberries.ru/catalog/${article}/detail.aspx)`;
}

function designMarkdown(links) {
  if (!links?.length) return "-";
  if (links.length === 1) return `[дизайн](${links[0]})`;
  return links.map((link, index) => `[дизайн ${index + 1}](${link})`).join(", ");
}

function crmIdText(ids) {
  if (!ids?.length) return "-";
  return ids.map((id) => valueOrDash(id)).join(", ");
}

function problemByFlag(value, rich = false) {
  if (rich) return Number(value) === 0 ? "да" : "-";
  return Number(value) === 1 ? "-" : "да";
}

function fboStockText(baseByArticle, article) {
  const stock = baseByArticle.get(article)?.fbo;
  return Number.isFinite(stock) ? String(Math.round(stock)) : "-";
}

const CONTENT_COLUMNS = [
  "CRM ID", "Артикул", "Дизайн", "Название товара", "Бренд", "Остаток FBO", "Категория", "Кабинет",
  "Проблема рекомендации", "Проблема рич-контент", "Проблема видео",
];
const CABINET_COLUMN = CONTENT_COLUMNS.indexOf("Кабинет");
const PROBLEM_COLUMNS = [8, 9, 10];

function countProblems(tableRows) {
  const totals = { recommendations: 0, rich: 0, video: 0, withoutProblems: 0 };
  for (const cells of tableRows) {
    const [recommendations, rich, video] = PROBLEM_COLUMNS.map((index) => cells[index] === "да");
    totals.recommendations += Number(recommendations);
    totals.rich += Number(rich);
    totals.video += Number(video);
    totals.withoutProblems += Number(!recommendations && !rich && !video);
  }
  return totals;
}

function buildPachcaMessage({ tableRows, generatedAt, stockDate, planMonth, uncheckedTariffRows }) {
  const byCabinet = new Map();
  for (const cells of tableRows) {
    const cabinet = cells[CABINET_COLUMN] === "-" ? "Кабинет не определён" : cells[CABINET_COLUMN];
    if (!byCabinet.has(cabinet)) byCabinet.set(cabinet, []);
    byCabinet.get(cabinet).push(cells);
  }

  function countsText(rows) {
    const { recommendations, rich, video } = countProblems(rows);
    return `${rows.length} карточек · рекомендации продавца: ${recommendations} · рич-контент: ${rich} · видео: ${video}`;
  }

  const lines = [
    `**${INCOMPLETE_CONTENT_MESSAGE_TITLE}**`,
    "",
    `_Сформировано: ${formatMskDateTime(generatedAt)}_`,
    `_Фильтр: план продаж за ${planMonth.slice(0, 7)} > 10 или FBO > 10 на ${stockDate}._`,
    "",
    `**Всего:** ${countsText(tableRows)}`,
  ];
  if (uncheckedTariffRows) {
    lines.push("", "Карточек, для которых не удалось определить доступность рекомендаций по тарифу — " + uncheckedTariffRows + ".");
  }
  if (byCabinet.size) {
    const cabinets = [...byCabinet.keys()].sort((a, b) => a.localeCompare(b, "ru"));
    lines.push("", "**По кабинетам**");
    for (const cabinet of cabinets) {
      lines.push(`• **${cabinet}:** ${countsText(byCabinet.get(cabinet))}`);
    }
    lines.push("", "Артикулы и проблемы по каждой карточке — во вложении.");
  }
  return lines.join("\n");
}

function buildMarkdown({
  rows,
  allRows,
  baseByArticle,
  stockDate,
  cabinetByArticle,
  designLinksByArticle,
  crmIdsByArticle,
  cardsByArticle,
  planMonth,
  generatedAt,
  uncheckedTariffRows,
}) {
  const generatedAtText = formatMskDateTime(generatedAt);
  const buildContentTableRows = (sourceRows) => sourceRows.map((row) => {
    const article = row.article;
    const card = cardsByArticle.get(article);
    const brand = String(card?.selling?.brand_name || "").trim();
    const productName = row.product_name || card?.imt_name || card?.slug || "-";
    const category = row.category_name || card?.subj_name || "-";
    return [
      crmIdText(crmIdsByArticle.get(article)),
      articleLink(article),
      designMarkdown(designLinksByArticle.get(article)),
      valueOrDash(productName),
      valueOrDash(brand),
      fboStockText(baseByArticle, article),
      valueOrDash(category),
      valueOrDash(cabinetByArticle.get(article)),
      row.recommendation_problem === true ? "да" : "-",
      problemByFlag(row.has_rich, true),
      problemByFlag(row.has_video),
    ];
  });

  const tableRows = buildContentTableRows(rows);
  const allContentTableRows = buildContentTableRows(allRows);
  const baseStats = [...baseByArticle.values()].reduce(
    (acc, item) => {
      if (item.planQty > 10) acc.withPlan += 1;
      if (item.fbo > 10) acc.withFbo += 1;
      if (item.planQty > 10 && item.fbo > 10) acc.withBoth += 1;
      return acc;
    },
    { withPlan: 0, withFbo: 0, withBoth: 0 },
  );

  const problemSummary = countProblems(tableRows);
  const allContentSummary = countProblems(allContentTableRows);
  const tableHeader = [
    `| ${CONTENT_COLUMNS.join(" | ")} |`,
    `|${CONTENT_COLUMNS.map(() => "---").join("|")}|`,
  ];
  const exportBlock = (items) => [
    "| **Выгрузка** |",
    "|---|",
    `| ${items.map((item) => `- ${item}`).join("<br>")} |`,
  ];

  const notes = (filterLines) => [
    "## Примечания",
    "",
    ...filterLines,
    "",
    `**База отбора:** всего ${baseByArticle.size} артикулов; с планом продаж ${baseStats.withPlan}; с FBO > 10 ${baseStats.withFbo}; одновременно с планом и FBO > 10 ${baseStats.withBoth}.`,
    "",
    "**Статусы проблем:** открытый WB `card.json` по артикулу: `has_seller_recommendations`, `has_rich`, `media.has_video`.",
    "",
    "**Рекомендации продавца:** отсутствие считается проблемой только при доступной функции по тарифу кабинета или отдельно подключённой опции.",
    ...(uncheckedTariffRows ? [
      "Карточек, для которых не удалось определить доступность рекомендаций по тарифу — " + uncheckedTariffRows + ".",
    ] : []),
    "",
    "**CRM ID:** значение из Google Sheets потока дизайнов, колонка A по WB-артикулу из ссылок www.wildberries.ru в колонке E.",
    "",
    "**Кабинет:** значение из нашей БД: `mp.wb_core__card.account_id` / `mp.mp_core__realtime_stocks_data.account_id` -> `mp.accounts`; ИП Карпачев нормализуется в Паша 1, ИП Сытин - в Стас 1.",
    "",
    "**Дизайн:** ссылка из Google Sheets, колонка S по WB-артикулу из ссылок www.wildberries.ru в колонке E.",
    "",
    "**Бренд:** значение из WB card.json, поле selling.brand_name; если бренд не указан, стоит прочерк.",
    "",
    `**Остаток FBO:** сумма fbo_real из нашей БД \`mp.mp_core__realtime_stocks_data\` по WB-артикулу на ${stockDate}.`,
    "",
    "**Артикул:** markdown-ссылка на WB-карточку вида https://www.wildberries.ru/catalog/{артикул}/detail.aspx.",
    "",
  ];

  const markdownLines = [
    `# ${INCOMPLETE_CONTENT_REPORT_TITLE}`,
    "",
    "> **Сформировано:** " + generatedAtText,
    "",
    ...exportBlock([
      `Всего товаров: ${tableRows.length}`,
      `Проблема рекомендации: ${problemSummary.recommendations}`,
      `Проблема рич: ${problemSummary.rich}`,
      `Проблема видео: ${problemSummary.video}`,
    ]),
    "",
    ...tableHeader,
    ...tableRows.map((cells) => `| ${cells.join(" | ")} |`),
    "",
    ...notes([
      `**Фильтр базового списка:** артикулы из основной базы, где план продаж за месяц ${planMonth.slice(0, 7)} > 10 или FBO-остаток на ${stockDate} > 10.`,
      "",
      "**Фильтр проблем:** есть хотя бы одна проблема среди рекомендаций, рич-контента или видео.",
    ]),
  ];

  const allContentMarkdownLines = [
    "# Полный контент по Артикулам",
    "",
    "> **Сформировано:** " + generatedAtText,
    "",
    ...exportBlock([
      `Всего товаров: ${allContentTableRows.length}`,
      `Без проблем: ${allContentSummary.withoutProblems}`,
      `Проблема рекомендации: ${allContentSummary.recommendations}`,
      `Проблема рич: ${allContentSummary.rich}`,
      `Проблема видео: ${allContentSummary.video}`,
    ]),
    "",
    ...tableHeader,
    ...allContentTableRows.map((cells) => `| ${cells.join(" | ")} |`),
    "",
    ...notes([
      `**Фильтр базового списка:** все артикулы из основной базы, где план продаж за месяц ${planMonth.slice(0, 7)} > 10 или FBO-остаток на ${stockDate} > 10.`,
      "",
      "**Фильтр проблем:** не применяется; в таблицу включены товары и с проблемами, и без проблем.",
    ]),
  ];

  return {
    markdown: markdownLines.join("\n"),
    allContentMarkdown: allContentMarkdownLines.join("\n"),
    tableRows,
    allContentTableRows,
    problemSummary,
  };
}

function validateContentRows(tableRows, label) {
  const errors = [];
  for (const [index, cells] of tableRows.entries()) {
    if (cells.length !== CONTENT_COLUMNS.length) {
      errors.push(`${label} row ${index + 1}: expected ${CONTENT_COLUMNS.length} cells, got ${cells.length}`);
    }
    for (const problemIndex of PROBLEM_COLUMNS) {
      if (!["да", "-"].includes(cells[problemIndex])) {
        errors.push(`${label} row ${index + 1}: invalid problem value ${cells[problemIndex]}`);
      }
    }
    if (!/^-?\d+$|^-$/u.test(cells[5])) {
      errors.push(`${label} row ${index + 1}: invalid FBO stock ${cells[5]}`);
    }
  }
  return errors;
}

function validate(tableRows, allContentTableRows) {
  const errors = [
    ...validateContentRows(tableRows, "incomplete"),
    ...validateContentRows(allContentTableRows, "all-content"),
  ];
  if (errors.length) {
    throw new Error(`Validation failed:\n${errors.slice(0, 20).join("\n")}`);
  }
}

async function main() {
  const generatedAt = nowIso();
  const subscriptions = loadJamSubscriptions(todayInTbilisi());
  const { stockDate, planMonth, baseByArticle, cabinetByArticle } = await loadBaseArticlesFromMysql();
  const cardArticles = [...baseByArticle.keys()];

  process.stderr.write(`Base articles: ${baseByArticle.size}\n`);
  const [designs, cardsByArticle] = await Promise.all([
    loadDesigns(),
    loadCardsByArticle(cardArticles),
  ]);
  const allRows = buildContentRowsFromOpenWb(baseByArticle, cardsByArticle, subscriptions);
  const uncheckedTariffRows = allRows.filter((row) => row.recommendation_problem === null).length;
  const problemRows = filterProblemRows(allRows);
  process.stderr.write(`Problem rows after WB card.json filter: ${problemRows.length}\n`);
  process.stderr.write(`All base rows: ${allRows.length}\n`);
  const { markdown, allContentMarkdown, tableRows, allContentTableRows, problemSummary } = buildMarkdown({
    rows: problemRows,
    allRows,
    baseByArticle,
    stockDate,
    cabinetByArticle,
    designLinksByArticle: designs.designLinksByArticle,
    crmIdsByArticle: designs.crmIdsByArticle,
    cardsByArticle,
    planMonth,
    generatedAt,
    uncheckedTariffRows,
  });

  validate(tableRows, allContentTableRows);
  fs.writeFileSync(OUT_INCOMPLETE_MD, markdown, "utf8");
  fs.writeFileSync(OUT_ALL_CONTENT_MD, allContentMarkdown, "utf8");
  const pachcaMessage = buildPachcaMessage({ tableRows, generatedAt, stockDate, planMonth, uncheckedTariffRows });
  process.stdout.write(
    JSON.stringify(
      {
        incompleteOut: OUT_INCOMPLETE_MD,
        allContentOut: OUT_ALL_CONTENT_MD,
        pachcaMessage,
        baseArticles: baseByArticle.size,
        problemRows: problemRows.length,
        allBaseRows: allRows.length,
        recommendationProblemRows: problemSummary.recommendations,
        stockDate,
        planMonth,
      },
      null,
      2,
    ) + "\n",
  );
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
