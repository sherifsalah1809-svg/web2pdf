// Web2PDF browser UI: builds a job request from the form, submits it,
// then polls /api/jobs/<id> until the job finishes, rendering live
// per-site progress and, at the end, download links.

const sitesContainer = document.getElementById("sites-container");
const addSiteBtn = document.getElementById("add-site");
const form = document.getElementById("job-form");
const submitBtn = document.getElementById("submit-btn");
const formError = document.getElementById("form-error");
const progressCard = document.getElementById("progress-card");
const sitesProgressEl = document.getElementById("sites-progress");
const jobLogEl = document.getElementById("job-log");
const resultsCard = document.getElementById("results-card");
const resultsListEl = document.getElementById("results-list");

let pollHandle = null;
let currentJobId = null;

function siteRowTemplate() {
  const row = document.createElement("div");
  row.className = "site-row";
  row.innerHTML = `
    <input type="url" class="site-url" placeholder="https://example.com" required>
    <input type="text" class="site-name" placeholder="Label (optional)">
    <button type="button" class="remove-site" title="Remove this URL">&times;</button>
  `;
  row.querySelector(".remove-site").addEventListener("click", () => {
    row.remove();
    updateRemoveButtons();
  });
  return row;
}

function updateRemoveButtons() {
  const rows = sitesContainer.querySelectorAll(".site-row");
  rows.forEach((row) => {
    row.querySelector(".remove-site").disabled = rows.length <= 1;
  });
}

addSiteBtn.addEventListener("click", () => {
  sitesContainer.appendChild(siteRowTemplate());
  updateRemoveButtons();
});

function collectSites() {
  return Array.from(sitesContainer.querySelectorAll(".site-row")).map((row) => ({
    url: row.querySelector(".site-url").value.trim(),
    name: row.querySelector(".site-name").value.trim(),
  })).filter((s) => s.url);
}

function showError(message) {
  formError.textContent = message;
  formError.hidden = false;
}

function clearError() {
  formError.hidden = true;
  formError.textContent = "";
}

function statusBadge(status) {
  const span = document.createElement("span");
  span.className = `status-badge status-${status}`;
  span.textContent = status;
  return span;
}

function renderSitesProgress(sites) {
  sitesProgressEl.innerHTML = "";
  sites.forEach((site) => {
    const row = document.createElement("div");
    row.className = "site-progress-row";

    const title = document.createElement("div");
    title.className = "title";
    title.textContent = site.name;
    title.appendChild(statusBadge(site.status));
    row.appendChild(title);

    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = `${site.pages_crawled} page(s) crawled` +
      (site.pages_failed ? `, ${site.pages_failed} failed` : "") +
      (site.words_extracted ? ` — ${site.words_extracted} words extracted` : "");
    row.appendChild(meta);

    if (site.errors && site.errors.length) {
      const errBox = document.createElement("div");
      errBox.className = "meta";
      errBox.style.color = "#b3281e";
      errBox.textContent = site.errors.slice(0, 3).join(" · ");
      row.appendChild(errBox);
    }

    sitesProgressEl.appendChild(row);
  });
}

function renderResults(job) {
  if (!job.files || !job.files.length) {
    resultsCard.hidden = true;
    return;
  }
  resultsListEl.innerHTML = "";
  job.files.forEach((filename) => {
    const li = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = filename;
    const link = document.createElement("a");
    link.href = `/api/jobs/${job.id}/files/${encodeURIComponent(filename)}`;
    link.textContent = "Download";
    li.appendChild(label);
    li.appendChild(link);
    resultsListEl.appendChild(li);
  });
  resultsCard.hidden = false;
}

async function pollJob(jobId) {
  try {
    const resp = await fetch(`/api/jobs/${jobId}`);
    if (!resp.ok) {
      throw new Error(`Status check failed (HTTP ${resp.status})`);
    }
    const job = await resp.json();
    job.id = jobId;

    renderSitesProgress(job.sites);
    jobLogEl.textContent = job.log.join("\n");
    jobLogEl.scrollTop = jobLogEl.scrollHeight;

    if (job.status === "done") {
      clearInterval(pollHandle);
      submitBtn.disabled = false;
      submitBtn.textContent = "Crawl & export PDF";
      renderResults(job);
    } else if (job.status === "error") {
      clearInterval(pollHandle);
      submitBtn.disabled = false;
      submitBtn.textContent = "Crawl & export PDF";
      showError(job.error || "The job failed unexpectedly.");
    }
  } catch (err) {
    clearInterval(pollHandle);
    submitBtn.disabled = false;
    submitBtn.textContent = "Crawl & export PDF";
    showError(err.message);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearError();

  const sites = collectSites();
  if (!sites.length) {
    showError("Add at least one seed URL.");
    return;
  }

  const payload = {
    sites,
    combine: document.getElementById("combine").checked,
    crawl: {
      max_depth: Number(document.getElementById("max_depth").value),
      max_pages: Number(document.getElementById("max_pages").value),
      delay_seconds: Number(document.getElementById("delay_seconds").value),
      include_subdomains: document.getElementById("include_subdomains").checked,
      respect_robots: document.getElementById("respect_robots").checked,
      url_include_regex: document.getElementById("url_include_regex").value.trim(),
      url_exclude_regex: document.getElementById("url_exclude_regex").value.trim(),
    },
  };

  submitBtn.disabled = true;
  submitBtn.textContent = "Starting…";
  resultsCard.hidden = true;

  try {
    const resp = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || "Could not start the job.");
    }

    currentJobId = data.job_id;
    progressCard.hidden = false;
    sitesProgressEl.innerHTML = "";
    jobLogEl.textContent = "";
    submitBtn.textContent = "Running…";

    if (pollHandle) clearInterval(pollHandle);
    pollHandle = setInterval(() => pollJob(currentJobId), 1200);
    pollJob(currentJobId);
  } catch (err) {
    submitBtn.disabled = false;
    submitBtn.textContent = "Crawl & export PDF";
    showError(err.message);
  }
});

updateRemoveButtons();
