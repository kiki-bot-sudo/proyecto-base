const elements = {
  token: document.querySelector("#token"),
  account: document.querySelector("#account"),
  fromDate: document.querySelector("#from-date"),
  toDate: document.querySelector("#to-date"),
  delay: document.querySelector("#delay"),
  refresh: document.querySelector("#refresh"),
  status: document.querySelector("#status"),
  opening: document.querySelector("#opening"),
  income: document.querySelector("#income"),
  expense: document.querySelector("#expense"),
  closing: document.querySelector("#closing"),
  periodLabel: document.querySelector("#period-label"),
  chart: document.querySelector("#chart"),
  points: document.querySelector("#points"),
  duplicateTest: document.querySelector("#duplicate-test"),
  mutationResult: document.querySelector("#mutation-result"),
};

const ACCOUNTS_QUERY = `
  query Accounts {
    viewer { name companyId permissions }
    accounts { id name currency }
  }
`;

const SERIES_QUERY = `
  query Series(
    $accountId: ID!
    $fromDate: Date!
    $toDate: Date!
    $delayMs: Int!
  ) {
    accountFinancialSeries(
      accountId: $accountId
      fromDate: $fromDate
      toDate: $toDate
      delayMs: $delayMs
    ) {
      accountId
      accountName
      currency
      fromDate
      toDate
      openingBalance
      closingBalance
      points {
        date
        totalIncome
        totalExpense
        net
        balance
      }
    }
  }
`;

const CREATE_TRANSACTION = `
  mutation CreateTransaction($input: CreateTransactionInput!) {
    createTransaction(input: $input) {
      id
      accountId
      transactionDate
      transactionType
      amount
      idempotencyKey
    }
  }
`;

async function graphql(query, variables = {}, signal = undefined) {
  const response = await fetch("/graphql", {
    method: "POST",
    signal,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${elements.token.value}`,
    },
    body: JSON.stringify({ query, variables }),
  });
  const payload = await response.json();
  if (!response.ok || payload.errors) {
    throw new Error(payload.errors?.[0]?.message ?? `HTTP ${response.status}`);
  }
  return payload.data;
}

function setStatus(message, isError = false) {
  elements.status.textContent = message;
  elements.status.classList.toggle("error", isError);
}

function formatMoney(value) {
  return new Intl.NumberFormat("es-MX", {
    style: "currency",
    currency: "MXN",
  }).format(Number(value));
}

async function loadAccounts() {
  setStatus("Cargando cuentas…");
  elements.account.innerHTML = "";
  try {
    const data = await graphql(ACCOUNTS_QUERY);
    for (const account of data.accounts) {
      const option = document.createElement("option");
      option.value = account.id;
      option.textContent = account.name;
      elements.account.append(option);
    }
    if (data.accounts.length === 0) {
      setStatus("La sesión no tiene cuentas disponibles.");
      return;
    }
    await loadSeries();
  } catch (error) {
    setStatus(error.message, true);
    clearDashboard();
  }
}

// TODO EXAMEN 4 — RESPUESTAS FUERA DE ORDEN
// Estrategia: AbortController + número de secuencia.
// - Cada consulta nueva cancela la anterior (AbortController), así el navegador
//   deja de esperar una respuesta que ya no interesa.
// - Además, cada consulta recibe un número de secuencia; solo la más reciente
//   puede pintar o limpiar el dashboard. Esto cubre el caso en que la respuesta
//   anterior ya había llegado antes de abortar.
// - Una cancelación (AbortError) no es un error: no se muestra ni se limpia nada.
let seriesController = null;
let seriesSequence = 0;

async function loadSeries() {
  if (!elements.account.value) return;
  const requestedAccount = elements.account.value;
  const requestedFrom = elements.fromDate.value;
  const requestedTo = elements.toDate.value;
  const delayMs = Number(elements.delay.value);

  seriesController?.abort();
  const controller = new AbortController();
  seriesController = controller;
  const sequence = ++seriesSequence;

  setStatus(`Consultando ${requestedFrom} a ${requestedTo}…`);
  try {
    const data = await graphql(
      SERIES_QUERY,
      {
        accountId: requestedAccount,
        fromDate: requestedFrom,
        toDate: requestedTo,
        delayMs,
      },
      controller.signal,
    );
    if (sequence !== seriesSequence) return; // respuesta obsoleta
    renderSeries(data.accountFinancialSeries);
    setStatus(`Actualizado: ${data.accountFinancialSeries.accountName}.`);
  } catch (error) {
    if (error.name === "AbortError" || sequence !== seriesSequence) return;
    setStatus(error.message, true);
    clearDashboard();
  } finally {
    if (seriesController === controller) seriesController = null;
  }
}

function clearDashboard() {
  for (const element of [
    elements.opening,
    elements.income,
    elements.expense,
    elements.closing,
  ]) {
    element.textContent = "$0.00";
    element.classList.remove("negative");
  }
  elements.chart.innerHTML = "";
  elements.points.innerHTML = "";
}

function renderSeries(series) {
  const totalIncome = series.points.reduce(
    (total, point) => total + Number(point.totalIncome),
    0,
  );
  const totalExpense = series.points.reduce(
    (total, point) => total + Number(point.totalExpense),
    0,
  );

  elements.opening.textContent = formatMoney(series.openingBalance);
  elements.income.textContent = formatMoney(totalIncome);
  elements.expense.textContent = formatMoney(totalExpense);
  elements.closing.textContent = formatMoney(series.closingBalance);
  elements.closing.classList.toggle(
    "negative",
    Number(series.closingBalance) < 0,
  );
  elements.periodLabel.textContent = `${series.fromDate} — ${series.toDate}`;

  elements.points.innerHTML = series.points
    .map(
      (point) => `
        <tr>
          <td>${point.date}</td>
          <td>${formatMoney(point.totalIncome)}</td>
          <td>${formatMoney(point.totalExpense)}</td>
          <td class="${Number(point.net) < 0 ? "negative" : ""}">${formatMoney(point.net)}</td>
          <td class="${Number(point.balance) < 0 ? "negative" : ""}">${formatMoney(point.balance)}</td>
        </tr>
      `,
    )
    .join("");

  renderChart(series.points);
}

function renderChart(points) {
  if (points.length === 0) {
    elements.chart.innerHTML = "<p>No hay puntos para mostrar.</p>";
    return;
  }

  const width = Math.max(720, points.length * 92);
  const height = 250;
  const left = 54;
  const right = 18;
  const top = 18;
  const bottom = 38;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const allValues = points.flatMap((point) => [
    0,
    Number(point.totalIncome),
    Number(point.totalExpense),
    Number(point.balance),
  ]);
  const min = Math.min(...allValues);
  const max = Math.max(...allValues);
  const range = max - min || 1;
  const x = (index) =>
    left + (plotWidth * (index + 0.5)) / Math.max(points.length, 1);
  const y = (value) => top + ((max - value) / range) * plotHeight;
  const zeroY = y(0);
  const barWidth = Math.min(24, plotWidth / points.length / 3);

  const bars = points
    .map((point, index) => {
      const income = Number(point.totalIncome);
      const expense = Number(point.totalExpense);
      return `
        <rect x="${x(index) - barWidth - 2}" y="${y(income)}"
          width="${barWidth}" height="${Math.abs(zeroY - y(income))}"
          fill="var(--income)">
          <title>${point.date}: ingresos ${formatMoney(income)}</title>
        </rect>
        <rect x="${x(index) + 2}" y="${y(expense)}"
          width="${barWidth}" height="${Math.abs(zeroY - y(expense))}"
          fill="var(--expense)">
          <title>${point.date}: egresos ${formatMoney(expense)}</title>
        </rect>
      `;
    })
    .join("");

  const line = points
    .map((point, index) => `${x(index)},${y(Number(point.balance))}`)
    .join(" ");

  const labels = points
    .map(
      (point, index) => `
        <text x="${x(index)}" y="${height - 13}" text-anchor="middle"
          font-size="10" fill="#667985">${point.date.slice(5)}</text>
      `,
    )
    .join("");

  elements.chart.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img"
      aria-label="Ingresos, egresos y saldo acumulado">
      <line x1="${left}" y1="${zeroY}" x2="${width - right}" y2="${zeroY}"
        stroke="#9aabb3" stroke-width="1" />
      ${bars}
      <polyline points="${line}" fill="none" stroke="var(--balance)"
        stroke-width="3" stroke-linejoin="round" stroke-linecap="round" />
      ${points
        .map(
          (point, index) => `
            <circle cx="${x(index)}" cy="${y(Number(point.balance))}" r="4"
              fill="var(--balance)">
              <title>${point.date}: saldo ${formatMoney(point.balance)}</title>
            </circle>
          `,
        )
        .join("")}
      ${labels}
    </svg>
  `;
}

async function runDuplicateTest() {
  if (!elements.account.value) return;
  const key = crypto.randomUUID();
  const input = {
    accountId: elements.account.value,
    transactionDate: elements.toDate.value,
    transactionType: "INCOME",
    amount: "10.00",
    idempotencyKey: key,
  };

  elements.duplicateTest.disabled = true;
  elements.mutationResult.textContent = "Enviando…";
  try {
    const first = await graphql(CREATE_TRANSACTION, { input });
    const second = await graphql(CREATE_TRANSACTION, { input });
    elements.mutationResult.textContent = JSON.stringify(
      {
        firstId: first.createTransaction.id,
        secondId: second.createTransaction.id,
        sameId:
          first.createTransaction.id === second.createTransaction.id,
        key,
      },
      null,
      2,
    );
    await loadSeries();
  } catch (error) {
    elements.mutationResult.textContent = `Error: ${error.message}`;
  } finally {
    elements.duplicateTest.disabled = false;
  }
}

elements.refresh.addEventListener("click", loadSeries);
elements.account.addEventListener("change", loadSeries);
elements.token.addEventListener("change", loadAccounts);
elements.duplicateTest.addEventListener("click", runDuplicateTest);

loadAccounts();
