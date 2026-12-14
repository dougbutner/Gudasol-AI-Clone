import "brand/tokens.css"
import "brand/chrome.css"
import "brand/buttons.css"
import "./desk.css"
import { mountTetraChrome } from "brand/chrome.js"

const ALL_DESTINATIONS = [
  "youtube",
  "tiktok",
  "instagram",
  "facebook",
  "snapchat",
  "x",
  "threads",
  "reddit",
  "linkedin",
  "pinterest",
]

const state = {
  status: null,
  niche: null,
  message: "",
  bad: false,
  busy: false,
  editId: 0,
  copy: null,
  pastDay: "",
  pastId: 0,
  form: null,
  clearUrls: false,
  jump: false,
  progress: null,
  skool: null,
  skoolId: 0,
  skoolEdit: false,
  promo: null,
  promoEdit: "",
  promoNotes: [],
  ideas: null,
  ideasLoading: "",
  learn: null,
  learnForm: null,
  picks: { short: new Set(), source: new Set() },
}

mountTetraChrome({
  home: "/",
  blurb: "CEO desk · niche shorts",
  nav: [
    { href: "#queue", label: "Queue" },
    { href: "#past", label: "Past" },
    { href: "#learn", label: "Learn" },
    { href: "#skool", label: "Skool" },
    { href: "#promo", label: "Promo" },
    { href: "#settings", label: "Settings" },
    { href: "#actions", label: "Actions" },
  ],
  footer: [
    { href: "#queue", label: "Queue" },
    { href: "#past", label: "Past" },
    { href: "#learn", label: "Learn" },
    { href: "#skool", label: "Skool" },
    { href: "#promo", label: "Promo" },
    { href: "#settings", label: "Settings" },
    { href: "https://tetra.earth", label: "tetra.earth" },
  ],
})

const app = document.getElementById("app")

async function api(path, body) {
  const opts = body
    ? {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    : { cache: "no-store" }
  const res = await fetch(path, opts)
  const data = await res.json().catch(() => ({}))
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || data.note || `request failed (${res.status})`)
  }
  return data
}

function setMsg(text, bad = false) {
  state.message = text
  state.bad = bad
}

function currentNiche() {
  if (!state.status?.niches?.length) return null
  return state.status.niches.find((n) => n.name === state.niche) || state.status.niches[0]
}

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
}

function num(value) {
  if (value === null || value === undefined || value === "") return "—"
  const n = Number(value)
  if (!Number.isFinite(n)) return "—"
  if (Math.abs(n - Math.round(n)) < 0.001) return String(Math.round(n))
  if (Math.abs(n) < 10) return n.toFixed(2)
  return String(Math.round(n))
}

function count(n) {
  const v = Number(n)
  if (!Number.isFinite(v)) return "—"
  if (v >= 1000000) return `${(v / 1000000).toFixed(v >= 10000000 ? 0 : 1)}M`
  if (v >= 1000) return `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)}k`
  return String(v)
}

function ago(iso) {
  const then = Date.parse(iso)
  if (!then) return ""
  const days = Math.floor((Date.now() - then) / 86400000)
  return days <= 0 ? "today" : `${days}d ago`
}

function postQueue(niche) {
  return (niche?.shorts || [])
    .filter((short) => short.status === "rendered" && !(short.platforms || []).some((p) => p.state === "posted"))
    .sort((a, b) => {
      const ag = a.queue_pos == null ? 1 : 0
      const bg = b.queue_pos == null ? 1 : 0
      if (ag !== bg) return ag - bg
      if (ag === 0 && a.queue_pos !== b.queue_pos) return a.queue_pos - b.queue_pos
      return a.id - b.id
    })
}

function chip(p, id, act = "retry") {
  const cls = `desk__chip is-${esc(p.state)}`
  if (p.state === "error") {
    return `<button class="${cls}" type="button" data-act="${esc(act)}" data-id="${id}" data-platform="${esc(p.platform)}" title="${esc(p.error || "Retry this platform")}">${esc(p.platform)}</button>`
  }
  const label = p.state === "posted" && p.url
    ? `<a href="${esc(p.url)}" target="_blank" rel="noreferrer">${esc(p.platform)}</a>`
    : esc(p.platform)
  const tip = p.error ? ` title="${esc(p.error)}"` : ""
  return `<span class="${cls}"${tip}>${label}</span>`
}

function skoolChip(p, id) {
  return chip(p, id, "skool-retry")
}

function postedCalendar(days, selected) {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/Chicago" })
  const shift = (iso, n) => {
    const [y, m, d] = iso.split("-").map(Number)
    return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10)
  }
  const by = new Map((days || []).map((day) => [day.day, day]))
  let start = shift(today, -364)
  if (days?.length && days[0].day < start) start = days[0].day
  const [y, m, d] = start.split("-").map(Number)
  start = shift(start, -new Date(Date.UTC(y, m - 1, d)).getUTCDay())
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
  const weeks = []
  for (let cursor = start; cursor <= today; cursor = shift(cursor, 7)) {
    const cells = []
    let label = ""
    for (let i = 0; i < 7; i++) {
      const iso = shift(cursor, i)
      if (iso > today) break
      if (iso.slice(8) === "01" || (!label && i === 0 && weeks.length === 0)) label = months[Number(iso.slice(5, 7)) - 1]
      if (iso.slice(8) === "01") label = months[Number(iso.slice(5, 7)) - 1]
      const count = by.get(iso)?.count || 0
      cells.push({ iso, count, level: count >= 4 ? 4 : count })
    }
    if (cells.length) weeks.push({ label, cells })
  }
  let picked = null
  if (selected) picked = by.get(selected) || { day: selected, count: 0, titles: [] }
  else if (days?.length) picked = days[days.length - 1]
  const grid = weeks
    .map(
      (week) => `
      <div class="desk__week">
        <span class="desk__month">${esc(week.label)}</span>
        ${week.cells
          .map(
            (cell) =>
              `<button class="desk__day is-${cell.level}${picked && picked.day === cell.iso ? " is-on" : ""}" type="button" data-act="past-day" data-day="${esc(cell.iso)}" title="${esc(cell.iso)} · ${cell.count} posted"></button>`,
          )
          .join("")}
      </div>`,
    )
    .join("")
  const list = picked
    ? `<h3>${esc(picked.day)} · ${picked.count} posted</h3>
       ${(picked.titles || []).length
         ? `<ul class="desk__past-list">${picked.titles
             .map((item) => {
               const title = item && typeof item === "object" ? item.title : item
               const id = item && typeof item === "object" ? Number(item.id) : 0
               return `<li><button class="desk__past-open${state.pastId === id ? " is-on" : ""}" type="button" data-act="past-open" data-id="${id}">${esc(title)}</button></li>`
             })
             .join("")}</ul>`
         : `<p class="desk__empty">No shorts posted this day.</p>`}`
    : `<p class="desk__empty">No shorts posted yet.</p>`
  return `
    <div class="desk__cal-wrap">
      <div class="desk__dows" aria-hidden="true"><span></span><span></span><span>Mon</span><span></span><span>Wed</span><span></span><span>Fri</span><span></span></div>
      <div class="desk__cal">${grid}</div>
    </div>
    <div class="desk__legend"><span>Less</span><i class="desk__day is-0"></i><i class="desk__day is-1"></i><i class="desk__day is-2"></i><i class="desk__day is-3"></i><i class="desk__day is-4"></i><span>More</span></div>
    ${list}
  `
}

function shortCard(short, nextId, queueIds) {
  const errors = (short.platforms || []).filter((p) => p.state === "error")
  const queued = queueIds.has(short.id)
  const editing = state.editId === short.id
  const copy = state.copy && state.copy.id === short.id ? state.copy : null
  const title = copy ? copy.title : short.post_title || short.title || ""
  const description = copy ? copy.description : short.post_description || ""
  const tagsText = copy ? copy.tags : (short.post_tags || []).join(", ")
  const tags = (short.post_tags || []).map((tag) => `<span class="desk__tag">${esc(tag)}</span>`).join("")
  return `
              <article class="desk__short${short.id === nextId ? " is-next" : ""}" data-short="${short.id}">
                <div class="desk__short-head">
                  <label class="desk__pick"><input type="checkbox" data-pick="short" data-id="${short.id}" ${state.picks.short.has(short.id) ? "checked" : ""} /></label>
                  <div>
                    ${short.id === nextId ? `<p class="desk__next">Next up</p>` : ""}
                    ${
                      editing
                        ? `<div class="desk__field-block">
                            <label for="edit_title">Title</label>
                            <input id="edit_title" value="${esc(title)}" />
                          </div>`
                        : `<h3 class="desk__short-title desk__editable" data-act="edit" data-id="${short.id}">#${short.id} · ${esc(short.post_title || short.title || "untitled")}</h3>`
                    }
                    <p class="desk__short-meta">${esc(short.status)} · ${esc(short.layout)} · ${esc(short.effect)} · ${esc(short.hook || "—")}${short.strategy ? ` · ${esc(short.strategy)}` : ""}${short.title ? ` · source ${esc(short.title)}` : ""}</p>
                  </div>
                  <div class="desk__actions">
                    ${short.status === "awaiting_approval" ? `<button class="tetra-btn" type="button" data-act="approve" data-id="${short.id}" ${state.busy ? "disabled" : ""}>Approve</button>` : ""}
                    <button class="tetra-btn" type="button" data-act="post" data-id="${short.id}" ${state.busy ? "disabled" : ""}>Post now</button>
                    ${queued ? `<button class="tetra-btn" type="button" data-act="to-top" data-id="${short.id}" ${state.busy ? "disabled" : ""}>To top</button>` : ""}
                    ${queued ? `<button class="tetra-btn" type="button" data-act="to-bottom" data-id="${short.id}" ${state.busy ? "disabled" : ""}>To bottom</button>` : ""}
                    <button class="tetra-btn" type="button" data-act="remove" data-id="${short.id}" ${state.busy ? "disabled" : ""}>Delete</button>
                  </div>
                </div>
                <video class="desk__player" controls preload="metadata" src="${esc(short.media || "")}"></video>
                ${
                  editing
                    ? `<div class="desk__field-block">
                        <label for="edit_description">Description</label>
                        <textarea id="edit_description" rows="4">${esc(description)}</textarea>
                      </div>
                      <div class="desk__field-block">
                        <label for="edit_tags">Tags</label>
                        <input id="edit_tags" value="${esc(tagsText)}" />
                      </div>
                      <div class="desk__actions">
                        <button class="tetra-btn" type="button" data-act="save-copy" data-id="${short.id}" ${state.busy ? "disabled" : ""}>Save</button>
                        <button class="tetra-btn" type="button" data-act="cancel-edit" ${state.busy ? "disabled" : ""}>Cancel</button>
                      </div>`
                    : `<p class="desk__copy desk__editable" data-act="edit" data-id="${short.id}">${short.post_description ? esc(short.post_description) : "Add description"}</p>
                       <div class="desk__tags desk__editable" data-act="edit" data-id="${short.id}">${tags || `<span class="desk__tag">Add tags</span>`}</div>`
                }
                <div class="desk__chips">${(short.platforms || []).map((p) => chip(p, short.id)).join("")}</div>
                ${errors.map((e) => `<p class="desk__error">${esc(e.platform)}: ${esc(e.error)}</p>`).join("")}
              </article>`
}

function render() {
  const y = window.scrollY
  const niche = currentNiche()
  const niches = state.status?.niches || []
  const urlsBox = app.querySelector("#queue_urls")
  if (urlsBox) {
    state.form = {
      urls: urlsBox.value,
      each: app.querySelector("#shorts_each")?.value || "3",
      n: app.querySelector("#fill_n")?.value || "10",
      ready: app.querySelector("#ready_min")?.value,
      posts: app.querySelector("#posts_per_day")?.value,
      gap: app.querySelector("#gap_hours")?.value,
      dest: [...app.querySelectorAll('input[name="dest"]:checked')].map((el) => el.value),
    }
  }
  if (app.querySelector("#learn_url") || app.querySelector("#learn_test")) {
    state.learnForm = {
      url: app.querySelector("#learn_url")?.value || "",
      test: app.querySelector("#learn_test")?.value || "20",
      rot: app.querySelector("#learn_rot")?.value || "0",
      lessons: Object.fromEntries(
        [...app.querySelectorAll("[data-lesson]")].map((el) => [el.getAttribute("data-lesson"), el.value]),
      ),
    }
  }
  if (state.clearUrls && state.form) state.form.urls = ""
  state.clearUrls = false
  if (location.hash === "#learn") {
    renderLearn()
    return
  }
  if (location.hash === "#skool") {
    renderSkool()
    return
  }
  if (location.hash === "#promo") {
    renderPromo()
    return
  }

  if (!niche) {
    app.innerHTML = `
      <div class="desk__field" aria-hidden="true"></div>
      <p class="eyebrow">CEO desk</p>
      <h1>Shorts board</h1>
      <p class="desk__lede">Waiting for the local API on port 8765.</p>
      ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
      <button class="tetra-btn" type="button" data-act="refresh">Retry</button>
    `
    bind()
    return
  }

  const settings = niche.settings || {}
  const form = state.form
  const destOn = form?.dest ? new Set(form.dest) : new Set(niche.destinations || [])
  const ready = niche.ready ?? 0
  const awaiting = (niche.shorts || []).filter((s) => s.status === "awaiting_approval").length
  const posted = (niche.shorts || []).filter((s) => (s.platforms || []).some((p) => p.state === "posted")).length
  const past = location.hash === "#past"
  const queue = postQueue(niche)
  const queueIds = new Set(queue.map((short) => short.id))
  const nextId = queue[0]?.id
  const opened = (niche.shorts || []).find((short) => short.id === state.pastId)
  const shown = [
    ...queue,
    ...(niche.shorts || []).filter((short) => !queueIds.has(short.id)).sort((a, b) => b.id - a.id),
  ]
  const sources = niche.queued_sources || []
  const nextSource = sources.find((source) => source.made < source.shorts_max) || null
  const howMany = form?.n || settings.ready_min || 50
  const meterOn = Boolean(state.progress?.on)
  const meterPct = state.progress?.pct || 0
  const meterLabel = state.progress?.label || "🎬 starting"
  const meterFile = String(meterLabel).match(/(\d+(?:\.\d+)?)%\s*$/)
  const meterBar = meterFile ? Math.round(Number(meterFile[1])) : meterPct
  const meterText = meterFile ? meterLabel : `${meterLabel} ${meterPct}%`

  app.innerHTML = `
    <div class="desk__field" aria-hidden="true"></div>
    <header class="desk__hero">
      <p class="eyebrow">CEO desk</p>
      <h1>${esc(niche.name)}</h1>
      <p class="desk__lede">
        Ready buffer, per-platform post state, and cadence settings.
        Channel: ${esc(niche.channel_title || "unknown")}.
        Updated ${esc(state.status.updated_at || "")}.
      </p>
    </header>

    <div class="desk__tabs" role="tablist">
      ${niches
        .map(
          (n) => `
        <button class="desk__tab ${n.name === niche.name ? "is-active" : ""}" type="button" data-niche="${esc(n.name)}">
          ${esc(n.name)} · ${n.ready}/${n.settings?.ready_min ?? 50}
        </button>`,
        )
        .join("")}
    </div>

    ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}

    <div class="desk__meta">
      <div class="desk__stat"><strong>${ready}/${settings.ready_min ?? 50}</strong><span>Ready</span></div>
      <div class="desk__stat"><strong>${settings.posts_per_day ?? 5}</strong><span>Posts / day</span></div>
      <div class="desk__stat"><strong>${settings.gap_hours ?? 2}h</strong><span>Gap</span></div>
      <div class="desk__stat"><strong>${awaiting}</strong><span>Awaiting</span></div>
      <div class="desk__stat"><strong>${posted}</strong><span>With posts</span></div>
    </div>

    ${
      past
        ? `<section class="desk__panel" id="past">
            <h2>Past</h2>
            <p class="desk__short-meta">Posted shorts by Chicago day. A darker green means more shorts that day.</p>
            ${postedCalendar(niche.posted_days || [], state.pastDay)}
            ${opened ? shortCard(opened, 0, new Set()) : `<p class="desk__empty">Click a title to open that post.</p>`}
          </section>`
        : `
    <section class="desk__actions" id="actions">
      <p class="desk__next-video">${nextSource ? `🎬 Next video: ${esc(nextSource.title || nextSource.youtube_id)}` : "🎬 Next video: none queued, render will search"}</p>
      ${
        meterOn
          ? `<div class="desk__meter">
              <p class="desk__meter-label">${esc(meterText)}</p>
              <div class="desk__meter-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${meterBar}">
                <span style="width:${meterBar}%"></span>
              </div>
            </div>`
          : ""
      }
      <button class="tetra-btn" type="button" data-act="refresh" ${state.busy ? "disabled" : ""}>Refresh</button>
      <button class="tetra-btn" type="button" data-act="fill" ${state.busy ? "disabled" : ""}>🎬 Render one</button>
      <div class="desk__field-block desk__fill-n">
        <label for="fill_n">How many</label>
        <input id="fill_n" type="number" min="1" value="${esc(howMany)}" />
      </div>
      <button class="tetra-btn" type="button" data-act="fill-n" ${state.busy ? "disabled" : ""}>Render this many</button>
      <button class="tetra-btn" type="button" data-act="place" ${state.busy ? "disabled" : ""}>Place cadence</button>
      <button class="tetra-btn" type="button" data-act="review" ${state.busy ? "disabled" : ""}>Review</button>
    </section>

    <section class="desk__panel" id="settings">
      <h2>Settings</h2>
      <div class="desk__row">
        <div class="desk__field-block">
          <label for="ready_min">Ready minimum</label>
          <input id="ready_min" type="number" min="1" value="${esc(form?.ready ?? settings.ready_min ?? 50)}" />
        </div>
        <div class="desk__field-block">
          <label for="posts_per_day">Posts per day</label>
          <input id="posts_per_day" type="number" min="1" value="${esc(form?.posts ?? settings.posts_per_day ?? 5)}" />
        </div>
        <div class="desk__field-block">
          <label for="gap_hours">Gap hours</label>
          <input id="gap_hours" type="number" min="0" step="0.5" value="${esc(form?.gap ?? settings.gap_hours ?? 2)}" />
        </div>
      </div>
      <p class="eyebrow">Destinations</p>
      <div class="desk__checks">
        ${ALL_DESTINATIONS.map(
          (name) => `
          <label><input type="checkbox" name="dest" value="${esc(name)}" ${destOn.has(name) ? "checked" : ""} /> ${esc(name)}</label>`,
        ).join("")}
      </div>
      <button class="tetra-btn" type="button" data-act="save-settings" ${state.busy ? "disabled" : ""}>Save settings</button>
    </section>

    <section class="desk__panel" id="queue">
      <h2>Add source</h2>
      <p class="desk__short-meta">Paste a playlist or video URLs. Every video is added in that order. Drag to reorder, then Render one cuts the 🎬 video. Render on a row cuts that video now. A new short goes to the top of the post queue.</p>
      <div class="desk__field-block">
        <label for="queue_urls">YouTube URLs</label>
        <textarea id="queue_urls" rows="5" placeholder="https://www.youtube.com/playlist?list=...&#10;https://youtu.be/... 5">${esc(form?.urls || "")}</textarea>
      </div>
      <div class="desk__ideas" id="ideas">
        <h3>Last 30 days</h3>
        ${
          state.ideas?.niche !== niche.name
            ? `<p class="desk__short-meta">Checking your top shorts and what is getting views now.</p>`
            : ""
        }
        ${
          state.ideas?.niche === niche.name && state.ideas.note
            ? `<p class="desk__short-meta">${esc(state.ideas.note)}</p>`
            : ""
        }
        ${
          state.ideas?.niche === niche.name && state.ideas.items?.length
            ? `<ol>${state.ideas.items
                .map((item) => {
                  const bits = [`${count(item.views)} views`]
                  if (item.comments != null) bits.push(`${count(item.comments)} comments`)
                  if (item.likes != null) bits.push(`${count(item.likes)} likes`)
                  if (item.engagement != null) bits.push(`${(Number(item.engagement) * 100).toFixed(1)}%`)
                  if (item.uploaded) bits.push(item.uploaded)
                  return `<li>
                    <a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(item.title)}</a>
                    <span class="desk__order-meta">${esc(bits.join(" · "))}</span>
                    <button class="tetra-btn" type="button" data-act="idea-add" data-url="${esc(item.url)}">Add to list</button>
                  </li>`
                })
                .join("")}</ol>`
            : ""
        }
      </div>
      <div class="desk__row">
        <div class="desk__field-block">
          <label for="shorts_each">Shorts per video</label>
          <input id="shorts_each" type="number" min="1" value="${esc(form?.each || "3")}" />
        </div>
        <button class="tetra-btn" type="button" data-act="queue-add" ${state.busy ? "disabled" : ""}>Add to list</button>
      </div>
      <div class="desk__order-wrap">
        <h3>Video order</h3>
        <p class="desk__short-meta">Top video is next. Drag to reorder. Check rows to delete several at once.</p>
        <div class="desk__actions">
          <button class="tetra-btn" type="button" data-act="pick-all" data-kind="source" data-ids="${sources.map((source) => source.id).join(",")}" ${state.busy || !sources.length ? "disabled" : ""}>${sources.length && sources.every((source) => state.picks.source.has(source.id)) ? "Clear" : "Select all"}</button>
          <button class="tetra-btn" type="button" data-act="remove-picked" data-kind="source" ${state.busy || !state.picks.source.size ? "disabled" : ""}>Delete selected${state.picks.source.size ? ` (${state.picks.source.size})` : ""}</button>
        </div>
        ${
          sources.length
            ? `<ol class="desk__order">${sources
                .map(
                  (source, index) => `
              <li draggable="true" data-sid="${source.id}" class="${nextSource && source.id === nextSource.id ? "is-next" : ""}">
                <label class="desk__pick"><input type="checkbox" data-pick="source" data-id="${source.id}" ${state.picks.source.has(source.id) ? "checked" : ""} /></label>
                <span class="desk__order-n">${nextSource && source.id === nextSource.id ? "🎬 Next" : index + 1}</span>
                <span class="desk__order-title">${esc(source.title || source.youtube_id)}</span>
                <span class="desk__order-meta">${source.made}/${source.shorts_max}${source.status === "download_failed" ? " · failed" : ""}</span>
                <button class="tetra-btn" type="button" data-act="render-source" data-id="${source.id}" ${state.busy ? "disabled" : ""}>Render</button>
                <button class="tetra-btn" type="button" data-act="remove-source" data-id="${source.id}" ${state.busy ? "disabled" : ""}>Delete</button>
              </li>`,
                )
                .join("")}</ol>`
            : `<p class="desk__empty">No videos waiting. Paste a playlist above.</p>`
        }
      </div>
    </section>

    <section class="desk__panel">
      <h2>Shorts</h2>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="pick-all" data-kind="short" data-ids="${shown.map((short) => short.id).join(",")}" ${state.busy || !shown.length ? "disabled" : ""}>${shown.length && shown.every((short) => state.picks.short.has(short.id)) ? "Clear" : "Select all"}</button>
        <button class="tetra-btn" type="button" data-act="remove-picked" data-kind="short" ${state.busy || !state.picks.short.size ? "disabled" : ""}>Delete selected${state.picks.short.size ? ` (${state.picks.short.size})` : ""}</button>
      </div>
      ${
        shown.length
          ? shown.map((short) => shortCard(short, nextId, queueIds)).join("")
          : `<p class="desk__empty">No shorts yet for this niche.</p>`
      }
      <div class="desk__order-wrap">
        <h3>Post order</h3>
        <p class="desk__short-meta">The top title posts next. A render just finished lands here.</p>
        ${
          queue.length
            ? `<ol class="desk__order">${queue
                .map(
                  (short, index) => `
              <li draggable="true" data-qid="${short.id}" class="${index === 0 ? "is-next" : ""}">
                <label class="desk__pick"><input type="checkbox" data-pick="short" data-id="${short.id}" ${state.picks.short.has(short.id) ? "checked" : ""} /></label>
                <span class="desk__order-n">${index === 0 ? "Next" : index + 1}</span>
                <span class="desk__order-title">${esc(short.post_title || short.title || "untitled")}</span>
                <button class="tetra-btn" type="button" data-act="remove" data-id="${short.id}" ${state.busy ? "disabled" : ""}>Delete</button>
              </li>`,
                )
                .join("")}</ol>`
            : `<p class="desk__empty">Nothing waiting to post.</p>`
        }
      </div>
    </section>`
    }
  `
  bind()
  const cal = app.querySelector(".desk__cal-wrap")
  if (cal) cal.scrollLeft = cal.scrollWidth
  if (state.jump) {
    state.jump = false
    const target = location.hash ? document.querySelector(location.hash) : null
    if (target) target.scrollIntoView()
  } else {
    window.scrollTo(0, y)
  }
  loadIdeas()
}

function loadIdeas() {
  const niche = currentNiche()
  if (!niche || location.hash === "#skool" || location.hash === "#promo") return
  if (state.ideas?.niche === niche.name || state.ideasLoading === niche.name) return
  state.ideasLoading = niche.name
  const name = niche.name
  api(`/api/suggestions?project=${encodeURIComponent(name)}`)
    .then((data) => {
      if (currentNiche()?.name !== name) return
      state.ideas = {
        niche: name,
        items: data.items || [],
        note: data.note || "",
      }
      state.ideasLoading = ""
      render()
    })
    .catch((err) => {
      if (currentNiche()?.name !== name) return
      state.ideas = { niche: name, items: [], note: String(err.message || err) }
      state.ideasLoading = ""
      render()
    })
}

function skoolCard(piece, posted) {
  const editing = state.skoolEdit && state.skoolId === piece.id
  const links = (piece.platforms || [])
    .filter((p) => p.url)
    .map(
      (p) =>
        `<p class="desk__short-meta"><a href="${esc(p.url)}" target="_blank" rel="noreferrer">${esc(p.platform)}</a>${p.stats ? ` · ${esc(p.stats)}` : ""}</p>`,
    )
    .join("")
  return `<article class="desk__short${posted ? " is-next" : ""}" id="skool-${piece.id}">
    <div class="desk__short-head">
      <div>
        <p class="desk__next">${esc(piece.code)} · ${esc(piece.status)}</p>
        ${
          editing
            ? `<div class="desk__field-block">
                <label for="skool_title">Title</label>
                <input id="skool_title" value="${esc(piece.title || "")}" />
              </div>`
            : `<h3 class="desk__short-title">${esc(piece.title || piece.lesson_title || "untitled")}</h3>`
        }
        <p class="desk__short-meta">${esc(piece.lesson)}${piece.youtube ? ` · <a href="${esc(piece.youtube)}" target="_blank" rel="noreferrer">film</a>` : ""}</p>
        ${links}
      </div>
      <div class="desk__actions">
        ${
          editing
            ? `<button class="tetra-btn" type="button" data-act="skool-save" data-id="${piece.id}" ${state.busy ? "disabled" : ""}>Save</button>
               <button class="tetra-btn" type="button" data-act="skool-cancel">Cancel</button>`
            : `<button class="tetra-btn" type="button" data-act="skool-edit" data-id="${piece.id}">Edit</button>
               <button class="tetra-btn" type="button" data-act="skool-regen" data-id="${piece.id}" ${state.busy ? "disabled" : ""}>Generate</button>
               ${posted ? "" : `<button class="tetra-btn" type="button" data-act="skool-post" data-id="${piece.id}" ${state.busy || !piece.body ? "disabled" : ""}>Post</button>`}`
        }
      </div>
    </div>
    ${
      editing
        ? `<div class="desk__field-block">
            <label for="skool_body">Story</label>
            <textarea id="skool_body" rows="24">${esc(piece.body || "")}</textarea>
          </div>`
        : `<pre class="desk__copy desk__skool-body">${esc(piece.body || "Not generated yet.")}</pre>`
    }
    <div class="desk__chips">${(piece.platforms || []).map((p) => skoolChip(p, piece.id)).join("")}</div>
  </article>`
}

function renderSkool() {
  const y = window.scrollY
  const data = state.skool
  if (!data) {
    app.innerHTML = `
      <div class="desk__field" aria-hidden="true"></div>
      <p class="eyebrow">CEO desk</p>
      <h1>Skool</h1>
      <p class="desk__lede">Loading published courses from janitor.</p>
      ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
      <button class="tetra-btn" type="button" data-act="skool-refresh">Refresh</button>
    `
    bind()
    return
  }
  const courses = data.courses || []
  const pieces = data.pieces || []
  const posted = pieces.filter((piece) => piece.status === "posted" || (piece.platforms || []).some((p) => p.url))
  const queued = pieces.filter((piece) => piece.body && !posted.some((item) => item.id === piece.id))
  const waiting = pieces.filter((piece) => !piece.body)
  app.innerHTML = `
    <div class="desk__field" aria-hidden="true"></div>
    <header class="desk__hero">
      <p class="eyebrow">CEO desk</p>
      <h1>Skool</h1>
      <p class="desk__lede">
        Generated speeches stay here until you edit, save, and post them.
        One ready piece goes out per Chicago day, separate from shorts.
      </p>
    </header>
    ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
    <section class="desk__actions" id="actions">
      <button class="tetra-btn" type="button" data-act="skool-refresh" ${state.busy ? "disabled" : ""}>Refresh</button>
      <button class="tetra-btn" type="button" data-act="skool-generate" ${state.busy ? "disabled" : ""}>Generate empty</button>
    </section>
    <section class="desk__panel">
      <h2>Courses</h2>
      <div class="desk__meta">
        ${
          courses.length
            ? courses
                .map(
                  (course) => `
            <div class="desk__stat">
              <strong>${esc(course.code)} ${course.posted}/${course.total}</strong>
              <span><a href="${esc(course.url)}" target="_blank" rel="noreferrer">${esc(course.title)}</a></span>
            </div>`,
                )
                .join("")
            : `<p class="desk__empty">No published courses with a classroom url yet.</p>`
        }
      </div>
    </section>
    <section class="desk__panel" id="past">
      <h2>Posted</h2>
      ${posted.length ? posted.map((piece) => skoolCard(piece, true)).join("") : `<p class="desk__empty">Nothing posted yet.</p>`}
    </section>
    <section class="desk__panel" id="queue">
      <h2>Generated</h2>
      <p class="desk__short-meta">Save keeps the edit and marks it ready. Post sends that speech now.</p>
      ${queued.length ? queued.map((piece) => skoolCard(piece, false)).join("") : `<p class="desk__empty">No generated speeches waiting.</p>`}
      ${
        waiting.length
          ? `<h3>Not generated</h3><ol class="desk__order">${waiting
              .map(
                (piece) => `
            <li>
              <span class="desk__order-n">${esc(piece.code)}</span>
              <span>${esc(piece.lesson_title || piece.lesson)}</span>
              <button class="tetra-btn" type="button" data-act="skool-regen" data-id="${piece.id}" ${state.busy ? "disabled" : ""}>Generate</button>
            </li>`,
              )
              .join("")}</ol>`
          : ""
      }
    </section>
  `
  bind()
  if (state.jump) {
    state.jump = false
    const target = location.hash ? document.querySelector(location.hash) : null
    if (target) target.scrollIntoView()
  } else {
    window.scrollTo(0, y)
  }
}

function promoCard(hit, place) {
  const draw = (version) => {
    const editing = state.promoEdit === `${hit.id}:${version.key}`
    const meta = [version.length, version.mention].filter(Boolean).join(" · ")
    return `<div class="desk__promo-version">
        <div class="desk__actions">
          <span class="desk__short-meta">${esc(version.label)}${meta ? ` · ${esc(meta)}` : ""}</span>
          <button class="tetra-btn" type="button" data-act="promo-copy">Copy</button>
          <button class="tetra-btn" type="button" data-act="promo-edit" data-id="${hit.id}" data-key="${esc(version.key)}">${editing ? "Close" : "Edit"}</button>
        </div>
        <pre class="desk__copy desk__skool-body">${esc(version.text || "Not generated yet.")}</pre>
        <div class="desk__promo-slide${editing ? " is-armed" : ""}">
          <div>
            ${
              editing
                ? `<textarea id="promo_note" rows="3" placeholder="How should this comment change?"></textarea>
                   <button class="tetra-btn" type="button" data-act="promo-again" data-id="${hit.id}" data-key="${esc(version.key)}" ${state.busy ? "disabled" : ""}>Generate</button>`
                : ""
            }
          </div>
        </div>
      </div>`
  }
  const answer = (hit.versions || []).filter((version) => version.key === "answer").map(draw).join("")
  const rest = (hit.versions || []).filter((version) => version.key !== "answer").map(draw).join("")
  return `<article class="desk__short" id="promo-${hit.id}">
    <div class="desk__short-head">
      <div>
        <p class="desk__next">${place ? `#${place} · ` : ""}${esc(hit.course_code)} · ${esc(hit.platform)} · ${esc(hit.status)}</p>
        <h3 class="desk__short-title"><a href="${esc(hit.url)}" target="_blank" rel="noreferrer">${esc(hit.title || "untitled")}</a></h3>
        <p class="desk__short-meta">${esc(hit.author)}${hit.posted_at ? ` · ${esc(ago(hit.posted_at))}` : ""}${
          hit.link_url
            ? ` · <a href="${esc(hit.link_url)}" target="_blank" rel="noreferrer">${esc(hit.link_label || "lesson")}</a>`
            : ""
        }</p>
        ${hit.stats ? `<p class="desk__short-meta">${esc(hit.stats)}</p>` : ""}
        ${hit.note && hit.status !== "skip" ? `<p class="desk__msg is-bad">${esc(hit.note)}</p>` : ""}
      </div>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="promo-generate" data-id="${hit.id}" ${state.busy ? "disabled" : ""}>Generate</button>
        <button class="tetra-btn" type="button" data-act="promo-shuffle" data-id="${hit.id}" ${state.busy ? "disabled" : ""}>Shuffle lengths</button>
        <button class="tetra-btn" type="button" data-act="promo-dismiss" data-id="${hit.id}" ${state.busy ? "disabled" : ""}>Dismiss</button>
      </div>
    </div>
    ${hit.post || hit.excerpt ? `<pre class="desk__promo-post">${esc(hit.post || hit.excerpt)}</pre>` : ""}
    ${
      hit.status === "skip"
        ? `<p class="desk__copy">${esc(hit.note || "Not about this course.")}</p>`
        : `${answer}${rest ? `<details class="desk__promo-rest"${(hit.versions || []).some((version) => state.promoEdit === `${hit.id}:${version.key}` && version.key !== "answer") ? " open" : ""}><summary>Other versions</summary>${rest}</details>` : ""}`
    }
  </article>`
}

function renderPromo() {
  const y = window.scrollY
  const data = state.promo
  if (!data) {
    app.innerHTML = `
      <div class="desk__field" aria-hidden="true"></div>
      <p class="eyebrow">CEO desk</p>
      <h1>Promo</h1>
      <p class="desk__lede">Loading comment drafts.</p>
      ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
      <button class="tetra-btn" type="button" data-act="promo-refresh">Refresh</button>
    `
    bind()
    return
  }
  const hits = data.hits || []
  const open = hits.filter((hit) => hit.status !== "skip")
  const skipped = hits.filter((hit) => hit.status === "skip")
  app.innerHTML = `
    <div class="desk__field" aria-hidden="true"></div>
    <header class="desk__hero">
      <p class="eyebrow">CEO desk</p>
      <h1>Promo</h1>
      <p class="desk__lede">
        Recent posts about published courses. Generate a comment, then copy it.
        Nothing here is posted for you.
      </p>
    </header>
    ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
    ${(state.promoNotes || []).length ? `<p class="desk__short-meta">${esc(state.promoNotes.join(" · "))}</p>` : ""}
    <section class="desk__actions">
      <button class="tetra-btn" type="button" data-act="promo-refresh" ${state.busy ? "disabled" : ""}>Refresh</button>
      <button class="tetra-btn" type="button" data-act="promo-find" ${state.busy ? "disabled" : ""}>Find</button>
      <button class="tetra-btn" type="button" data-act="promo-generate" ${state.busy ? "disabled" : ""}>Generate open</button>
    </section>
    <section class="desk__panel">
      <h2>Videos</h2>
      <p class="desk__short-meta">Best first, by views, likes, and comments.</p>
      ${
        open.filter((hit) => hit.platform === "youtube").length
          ? open
              .filter((hit) => hit.platform === "youtube")
              .map((hit, i) => promoCard(hit, hit.stats ? i + 1 : 0))
              .join("")
          : `<p class="desk__empty">No recent videos with views yet.</p>`
      }
    </section>
    <section class="desk__panel">
      <h2>Posts</h2>
      <p class="desk__short-meta">Best first. The full post stays on the card, with the exact counts beside it.</p>
      ${
        open.filter((hit) => hit.platform !== "youtube").length
          ? open
              .filter((hit) => hit.platform !== "youtube")
              .map((hit) => promoCard(hit))
              .join("")
          : `<p class="desk__empty">No posts yet. Find looks at the last 30 days.</p>`
      }
    </section>
    ${
      skipped.length
        ? `<section class="desk__panel"><h2>Skipped</h2>${skipped.map((hit) => promoCard(hit)).join("")}</section>`
        : ""
    }
  `
  bind()
  const slide = app.querySelector(".desk__promo-slide.is-armed")
  if (slide) {
    requestAnimationFrame(() => {
      slide.classList.add("is-open")
      app.querySelector("#promo_note")?.focus()
    })
  }
  if (state.jump) {
    state.jump = false
    const target = location.hash ? document.querySelector(location.hash) : null
    if (target) target.scrollIntoView()
  } else {
    window.scrollTo(0, y)
  }
}

function nicheTabs(active) {
  const niches = state.status?.niches || []
  return `<div class="desk__tabs" role="tablist">${niches
    .map(
      (n) => `<button class="desk__tab ${n.name === active ? "is-active" : ""}" type="button" data-niche="${esc(n.name)}">${esc(n.name)}</button>`,
    )
    .join("")}</div>`
}

function studyCard(row) {
  const back = row.status === "skipped"
  return `
    <article class="desk__short">
      <h3 class="desk__short-title">${esc(row.multiplier ?? "—")}× ${esc(row.title || row.youtube_id)}</h3>
      <p class="desk__short-meta">${esc(row.channel || "channel")} · ${esc(row.status)} · ${count(row.views)} views · ${count(row.likes)} likes · median ${count(row.median_views)} · ${esc(row.term || "")}</p>
      <p class="desk__short-meta"><a href="${esc(row.url)}" target="_blank" rel="noreferrer">${esc(row.url)}</a></p>
      ${
        row.status === "learned"
          ? `<p class="desk__short-meta">Strategy ${esc(row.strategy_slug || "")}</p>`
          : `<div class="desk__actions">
              ${row.status === "learn" ? `<p class="desk__short-meta">Queued to learn</p>` : `<button class="tetra-btn" type="button" data-act="learn-mark" data-id="${row.id}" data-status="learn" ${state.busy ? "disabled" : ""}>Learn</button>`}
              <button class="tetra-btn" type="button" data-act="learn-mark" data-id="${row.id}" data-status="${back ? "found" : "skipped"}" ${state.busy ? "disabled" : ""}>${back ? "Put back" : "Skip"}</button>
            </div>`
      }
    </article>`
}

function strategyCard(row) {
  const lesson = state.learnForm?.lessons?.[row.slug]
  const value = lesson === undefined ? row.lesson || "" : lesson
  return `
    <article class="desk__short">
      <h3 class="desk__short-title">${esc(row.name)} · ${esc(row.pool)}</h3>
      <p class="desk__short-meta">${esc(row.layout_mode || row.source_kind || "strategy")} · ${esc(row.pacing_profile || row.moviepy_hint || "none")} · ${esc(row.caption_style_id || "")} · ${esc(row.face_track_rule || "")} · ${row.samples || 0} reads · views ${num(row.median_views)} · likes ${num(row.median_likes)} · likes/views ${num(row.likes_per_view)} · watch ${num(row.avg_view_sec)}</p>
      <p>${esc(row.techniques || row.required_assets || "")}</p>
      ${row.strategy_doc_url ? `<p class="desk__short-meta"><a href="${esc(row.strategy_doc_url)}" target="_blank" rel="noreferrer">Strategy doc</a></p>` : ""}
      ${row.source_url ? `<p class="desk__short-meta"><a href="${esc(row.source_url)}" target="_blank" rel="noreferrer">${esc(row.source_url)}</a></p>` : ""}
      <div class="desk__field-block">
        <label for="lesson_${esc(row.slug)}">Lesson</label>
        <input id="lesson_${esc(row.slug)}" data-lesson="${esc(row.slug)}" value="${esc(value)}" />
      </div>
      <div class="desk__actions">
        ${["draft", "testing", "rotation", "retired"]
          .map(
            (pool) => `<button class="tetra-btn" type="button" data-act="learn-pool" data-slug="${esc(row.slug)}" data-pool="${pool}" ${state.busy || row.pool === pool ? "disabled" : ""}>${esc(pool)}</button>`,
          )
          .join("")}
      </div>
    </article>`
}

function renderLearn() {
  const y = window.scrollY
  const niche = currentNiche()
  const data = state.learn
  const form = state.learnForm || {}
  if (!niche || !data || data.niche !== niche.name) {
    app.innerHTML = `
      <div class="desk__field" aria-hidden="true"></div>
      <p class="eyebrow">CEO desk</p>
      <h1>Learn</h1>
      ${niche ? nicheTabs(niche.name) : ""}
      <p class="desk__lede">${niche ? "Loading strategies." : "Waiting for the local API on port 8765."}</p>
      ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
      <button class="tetra-btn" type="button" data-act="learn-refresh" ${state.busy ? "disabled" : ""}>Refresh</button>
    `
    bind()
    if (state.jump) {
      state.jump = false
    } else {
      window.scrollTo(0, y)
    }
    return
  }
  const study = data.study || []
  const queued = study.filter((row) => row.status === "learn")
  const found = study.filter((row) => row.status === "found")
  const learned = study.filter((row) => row.status === "learned")
  const skipped = study.filter((row) => row.status === "skipped")
  app.innerHTML = `
    <div class="desk__field" aria-hidden="true"></div>
    <header class="desk__hero">
      <p class="eyebrow">CEO desk</p>
      <h1>Learn</h1>
      <p class="desk__lede">
        The current short still renders first. A strategy is a bottom card on that file,
        and only on the chips below. Drafts stay off the quota until you move them to testing.
      </p>
    </header>
    ${nicheTabs(niche.name)}
    ${state.message ? `<p class="desk__msg ${state.bad ? "is-bad" : ""}">${esc(state.message)}</p>` : ""}
    <section class="desk__panel" id="learn">
      <h2>Next 10</h2>
      <p class="desk__short-meta">The first chip is the next short. An empty pool stays on the current render. Testing is ${esc(data.test_percent)}% and rotation is ${esc(data.rotation_percent)}%.</p>
      <div class="desk__tags">${(data.next || []).map((name) => {
        const missing = name === "testing" && !(data.strategies || []).some((row) => row.pool === "testing")
        const missingRot = name === "rotation" && !(data.strategies || []).some((row) => row.pool === "rotation")
        const label = missing || missingRot ? `${name} · current` : name
        return `<span class="desk__tag">${esc(label)}</span>`
      }).join("")}</div>
      <div class="desk__row">
        <div class="desk__field-block">
          <label for="learn_test">Testing %</label>
          <input id="learn_test" type="number" min="0" max="100" value="${esc(form.test ?? data.test_percent ?? 20)}" />
        </div>
        <div class="desk__field-block">
          <label for="learn_rot">Rotation %</label>
          <input id="learn_rot" type="number" min="0" max="100" value="${esc(form.rot ?? data.rotation_percent ?? 0)}" />
        </div>
      </div>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="learn-save" ${state.busy ? "disabled" : ""}>Save percents</button>
        <button class="tetra-btn" type="button" data-act="learn-refresh" ${state.busy ? "disabled" : ""}>Refresh</button>
        <button class="tetra-btn" type="button" data-act="learn-sheet" ${state.busy ? "disabled" : ""}>Update sheet</button>
      </div>
      <p class="desk__short-meta">${data.sheet_ready ? "Both niches use this one strategy list. A pool change applies to both." : "Set STRATEGY_SHEET_GUDASOL_ID and GOOGLE_APPLICATION_CREDENTIALS. Both niches use that one sheet."}</p>
    </section>
    <section class="desk__panel">
      <h2>Results</h2>
      <p class="desk__short-meta">Latest YouTube read, at least 24 hours after posting. Watch time stays blank until Analytics returns it.</p>
      ${(data.suggestions || []).map((line) => `<p>${esc(line)}</p>`).join("")}
      ${(data.results || [])
        .map(
          (row) => `<p class="desk__short-meta">${esc(row.label)} · ${row.samples} reads · views ${num(row.median_views)} · likes ${num(row.median_likes)} · likes/views ${num(row.likes_per_view)} · watch ${num(row.avg_view_sec)}</p>`,
        )
        .join("") || `<p class="desk__empty">No 24-hour reads yet.</p>`}
    </section>
    <section class="desk__panel">
      <h2>Strategies</h2>
      <p class="desk__short-meta">Move a draft to testing to enter the quota. Rotation is the share you keep after it proves out. The moviepy hint does not change the effect.</p>
      ${(data.strategies || []).length ? (data.strategies || []).map((row) => strategyCard(row)).join("") : `<p class="desk__empty">No strategies yet. Paste a video, or save a catalog block as a draft.</p>`}
    </section>
    <section class="desk__panel">
      <h2>Paste a video</h2>
      <p class="desk__short-meta">The file is measured for cuts and frame size, then deleted. The draft is a card, not a copy of the video.</p>
      <div class="desk__field-block">
        <label for="learn_url">YouTube URL</label>
        <input id="learn_url" value="${esc(form.url || "")}" placeholder="https://www.youtube.com/watch?v=..." />
      </div>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="learn-paste" ${state.busy ? "disabled" : ""}>Measure</button>
        <button class="tetra-btn" type="button" data-act="learn-pull" ${state.busy ? "disabled" : ""}>Learn queued</button>
      </div>
    </section>
    <section class="desk__panel">
      <h2>Outliers to study</h2>
      <p class="desk__short-meta">Pass 1 lists Shorts at least twice their own channel’s median. Nothing downloads until you press Learn, then Learn queued.</p>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="learn-find" ${state.busy ? "disabled" : ""}>Find outliers</button>
      </div>
      ${queued.length ? `<h3>Queued</h3>${queued.map((row) => studyCard(row)).join("")}` : ""}
      ${found.length ? found.map((row) => studyCard(row)).join("") : `<p class="desk__empty">No outliers yet.</p>`}
      ${learned.length ? `<h3>Learned</h3>${learned.map((row) => studyCard(row)).join("")}` : ""}
      ${skipped.length ? `<h3>Skipped</h3>${skipped.map((row) => studyCard(row)).join("")}` : ""}
    </section>
    <section class="desk__panel">
      <h2>HyperFrames on this Mac</h2>
      <p class="desk__short-meta">${esc(data.inventory_note || "Installed skills and catalog blocks. Browsing does not install them.")}${data.inventory_at ? ` Read ${esc(data.inventory_at)}.` : ""}</p>
      <div class="desk__actions">
        <button class="tetra-btn" type="button" data-act="learn-inventory" ${state.busy ? "disabled" : ""}>Refresh inventory</button>
      </div>
      <h3>Skills</h3>
      <div class="desk__tags">${(data.skills || []).length ? data.skills.map((row) => `<span class="desk__tag">${esc(row.title || row.name)}</span>`).join("") : `<span class="desk__tag">none read yet</span>`}</div>
      <h3>Catalog</h3>
      ${(data.catalog || [])
        .map(
          (row) => `<article class="desk__short">
            <h3 class="desk__short-title">${esc(row.title || row.name)}</h3>
            <p class="desk__short-meta">${esc(row.description || "")}</p>
            <button class="tetra-btn" type="button" data-act="learn-block" data-name="${esc(row.name)}" data-title="${esc(row.title || row.name)}" data-description="${esc(row.description || "")}" ${state.busy ? "disabled" : ""}>Save as draft</button>
          </article>`,
        )
        .join("") || `<p class="desk__empty">Refresh inventory to list catalog blocks.</p>`}
    </section>
  `
  bind()
  if (state.jump) {
    state.jump = false
    const target = location.hash ? document.querySelector(location.hash) : null
    if (target) target.scrollIntoView()
  } else {
    window.scrollTo(0, y)
  }
}

function bind() {
  app.querySelectorAll("[data-niche]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.niche = btn.getAttribute("data-niche")
      state.form = null
      state.learn = null
      state.ideas = null
      state.ideasLoading = ""
      state.editId = 0
      state.copy = null
      state.picks.short.clear()
      state.picks.source.clear()
      render()
      if (location.hash === "#learn") {
        const name = state.niche
        api(`/api/learn?project=${encodeURIComponent(name)}`)
          .then((data) => {
            if (state.niche === name) {
              state.learn = data
              render()
            }
          })
          .catch((err) => {
            setMsg(String(err.message || err), true)
            render()
          })
      }
    })
  })
  app.querySelectorAll("[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => onAction(btn.getAttribute("data-act"), btn))
  })
  app.querySelectorAll("[data-pick]").forEach((box) => {
    box.addEventListener("change", () => {
      const bag = state.picks[box.getAttribute("data-pick")]
      const id = Number(box.getAttribute("data-id"))
      if (box.checked) bag.add(id)
      else bag.delete(id)
      render()
    })
  })
  let fromId = ""
  app.querySelectorAll("[data-qid]").forEach((row) => {
    row.addEventListener("dragstart", (event) => {
      if (event.target.closest("button, input, label")) {
        event.preventDefault()
        return
      }
      fromId = row.getAttribute("data-qid") || ""
      event.dataTransfer.effectAllowed = "move"
      event.dataTransfer.setData("text/plain", fromId)
    })
    row.addEventListener("dragover", (event) => {
      event.preventDefault()
      row.classList.add("is-over")
    })
    row.addEventListener("dragleave", () => row.classList.remove("is-over"))
    row.addEventListener("drop", (event) => {
      event.preventDefault()
      const from = Number(fromId || event.dataTransfer.getData("text/plain"))
      const target = Number(row.getAttribute("data-qid"))
      const ids = [...app.querySelectorAll("[data-qid]")].map((el) => Number(el.getAttribute("data-qid")))
      const fromAt = ids.indexOf(from)
      const toAt = ids.indexOf(target)
      if (fromAt < 0 || toAt < 0 || fromAt === toAt) return
      ids.splice(toAt, 0, ids.splice(fromAt, 1)[0])
      commitOrder(ids)
    })
  })
  app.querySelectorAll(".desk__order button, .desk__pick").forEach((btn) => {
    btn.addEventListener("mousedown", (event) => event.stopPropagation())
  })
  let fromSource = ""
  app.querySelectorAll("[data-sid]").forEach((row) => {
    row.addEventListener("dragstart", (event) => {
      if (event.target.closest("button, input, label")) {
        event.preventDefault()
        return
      }
      fromSource = row.getAttribute("data-sid") || ""
      event.dataTransfer.effectAllowed = "move"
      event.dataTransfer.setData("text/plain", fromSource)
    })
    row.addEventListener("dragover", (event) => {
      event.preventDefault()
      row.classList.add("is-over")
    })
    row.addEventListener("dragleave", () => row.classList.remove("is-over"))
    row.addEventListener("drop", (event) => {
      event.preventDefault()
      const from = Number(fromSource || event.dataTransfer.getData("text/plain"))
      const target = Number(row.getAttribute("data-sid"))
      const ids = [...app.querySelectorAll("[data-sid]")].map((el) => Number(el.getAttribute("data-sid")))
      const fromAt = ids.indexOf(from)
      const toAt = ids.indexOf(target)
      if (fromAt < 0 || toAt < 0 || fromAt === toAt) return
      ids.splice(toAt, 0, ids.splice(fromAt, 1)[0])
      commitSources(ids)
    })
  })
}

async function commitSources(ids) {
  if (state.busy) return
  const niche = currentNiche()
  if (!niche || !ids.length) return
  state.busy = true
  render()
  try {
    const data = await api("/api/sources/order", { project: niche.name, ids })
    state.status = data.status
    setMsg("Video order saved.")
  } catch (err) {
    setMsg(String(err.message || err), true)
  } finally {
    state.busy = false
    render()
  }
}

async function commitOrder(ids) {
  if (state.busy) return
  const niche = currentNiche()
  if (!niche || !ids.length) return
  state.busy = true
  render()
  try {
    const data = await api("/api/queue/order", { project: niche.name, ids })
    state.status = data.status
    setMsg("Queue order saved.")
  } catch (err) {
    setMsg(String(err.message || err), true)
  } finally {
    state.busy = false
    render()
  }
}

async function onAction(act, btn) {
  if (act === "edit") {
    state.copy = null
    state.editId = Number(btn.getAttribute("data-id") || 0)
    render()
    return
  }
  if (act === "cancel-edit") {
    state.copy = null
    state.editId = 0
    render()
    return
  }
  if (act === "past-day") {
    state.pastDay = btn.getAttribute("data-day") || ""
    state.pastId = 0
    render()
    return
  }
  if (act === "idea-add") {
    const url = btn.getAttribute("data-url") || ""
    const box = app.querySelector("#queue_urls")
    if (box && url) {
      const lines = box.value.split(/\n/).map((line) => line.trim()).filter(Boolean)
      if (!lines.some((line) => line.split(/\s+/)[0] === url)) lines.push(url)
      box.value = lines.join("\n")
    }
    if (state.ideas?.items) state.ideas.items = state.ideas.items.filter((item) => item.url !== url)
    render()
    return
  }
  if (act === "past-open") {
    const id = Number(btn.getAttribute("data-id") || 0)
    state.pastId = state.pastId === id ? 0 : id
    render()
    return
  }
  if (act === "skool-open") {
    const id = Number(btn.getAttribute("data-id") || 0)
    state.skoolId = state.skoolId === id ? 0 : id
    state.skoolEdit = false
    render()
    return
  }
  if (act === "skool-edit") {
    state.skoolId = Number(btn.getAttribute("data-id") || 0)
    state.skoolEdit = true
    render()
    return
  }
  if (act === "skool-cancel") {
    state.skoolEdit = false
    render()
    return
  }
  if (act === "promo-edit") {
    const next = `${btn.getAttribute("data-id")}:${btn.getAttribute("data-key")}`
    state.promoEdit = state.promoEdit === next ? "" : next
    render()
    return
  }
  if (act === "promo-cancel") {
    state.promoEdit = ""
    render()
    return
  }
  if (act === "promo-copy") {
    const text = btn.closest(".desk__promo-version")?.querySelector("pre")?.textContent || ""
    const done = () => {
      setMsg("Copied.")
      render()
    }
    const fail = (err) => {
      setMsg(String(err.message || err), true)
      render()
    }
    window.focus()
    navigator.clipboard.writeText(text).then(done, () => {
      const box = document.createElement("textarea")
      box.value = text
      document.body.appendChild(box)
      box.select()
      const ok = document.execCommand("copy")
      box.remove()
      if (ok) done()
      else fail(new Error("Could not copy. Select the comment and copy it."))
    })
    return
  }
  if (act === "pick-all") {
    const kind = btn.getAttribute("data-kind")
    const ids = (btn.getAttribute("data-ids") || "").split(",").map(Number).filter((id) => id)
    const bag = state.picks[kind]
    const allOn = ids.length && ids.every((id) => bag.has(id))
    ids.forEach((id) => (allOn ? bag.delete(id) : bag.add(id)))
    render()
    return
  }
  if (state.busy && act !== "refresh" && act !== "skool-refresh" && act !== "promo-refresh") return
  const niche = currentNiche()
  const draft = {
    ready_min: Number(app.querySelector("#ready_min")?.value),
    posts_per_day: Number(app.querySelector("#posts_per_day")?.value),
    gap_hours: Number(app.querySelector("#gap_hours")?.value),
    destinations: [...app.querySelectorAll('input[name="dest"]:checked')].map((el) => el.value),
    urls: app.querySelector("#queue_urls")?.value || "",
    each: Math.max(1, Number(app.querySelector("#shorts_each")?.value) || 3),
    n: Math.max(1, Number(app.querySelector("#fill_n")?.value) || 1),
    short_id: Number(btn.getAttribute("data-id") || 0),
    title: app.querySelector("#edit_title")?.value || "",
    description: app.querySelector("#edit_description")?.value || "",
    tagsText: app.querySelector("#edit_tags")?.value || "",
    learnUrl: app.querySelector("#learn_url")?.value || "",
    learnTest: app.querySelector("#learn_test")?.value ?? "",
    learnRot: app.querySelector("#learn_rot")?.value ?? "",
    learnLesson: (() => {
      const slug = btn.getAttribute("data-slug") || ""
      return slug ? app.querySelector(`[data-lesson="${slug}"]`)?.value || "" : ""
    })(),
  }
  const promoBody = act === "promo-save" ? app.querySelector("#promo_body")?.value || "" : ""
  const promoNote = act === "promo-again" ? (app.querySelector("#promo_note")?.value || "").trim() : ""
  if (act === "promo-again" && !promoNote) {
    setMsg("Write how this comment should change.", true)
    render()
    return
  }
  if ((act === "to-top" || act === "to-bottom") && niche) {
    const ids = postQueue(niche).map((short) => short.id)
    const rest = ids.filter((id) => id !== draft.short_id)
    const next = act === "to-top" ? [draft.short_id, ...rest] : [...rest, draft.short_id]
    if (next.join(",") === ids.join(",")) return
    draft.ids = next
  }
  if (act === "save-copy") {
    state.copy = {
      id: draft.short_id,
      title: draft.title,
      description: draft.description,
      tags: draft.tagsText,
    }
  }
  if (act === "fill" || act === "fill-n" || act === "render-source") {
    state.progress = { on: true, label: "🎬 starting", pct: 0, title: "" }
  }
  state.busy = true
  render()
  try {
    if (act === "refresh") {
      await load()
      setMsg("Refreshed.")
    } else if (act === "fill" || act === "fill-n" || act === "render-source") {
      const body = { project: niche.name }
      if (act === "render-source") body.source_id = draft.short_id
      else body.count = act === "fill" ? 1 : draft.n
      const data = await api("/api/fill", body)
      state.status = data.status
      state.progress = null
      setMsg(data.note || `Rendered for ${niche.name}.`)
    } else if (act === "place") {
      const data = await api("/api/place", { project: niche.name })
      state.status = data.status
      setMsg(`Place ran for ${niche.name}.`)
    } else if (act === "review") {
      const data = await api("/api/review", { project: niche.name })
      state.status = data.status
      setMsg(`Review ran for ${niche.name}.`)
    } else if (act === "save-settings") {
      const data = await api("/api/settings", {
        project: niche.name,
        ready_min: draft.ready_min,
        posts_per_day: draft.posts_per_day,
        gap_hours: draft.gap_hours,
        destinations: draft.destinations,
      })
      state.status = data.status
      state.form = null
      setMsg("Settings saved.")
    } else if (act === "queue-add") {
      const items = []
      let current = null
      for (const bit of draft.urls.split(/\s+/)) {
        const token = bit.replace(/,+$/, "")
        if (!token) continue
        if (/^\d+$/.test(token) && current) {
          current.max = Math.max(1, Number(token))
          continue
        }
        if (/youtu(\.be|be\.com|be-nocookie\.com)\//i.test(token)) {
          if (current) items.push(current)
          current = { url: token, max: draft.each }
        }
      }
      if (current) items.push(current)
      if (!items.length) throw new Error("Paste one or more YouTube URLs.")
      const data = await api("/api/queue/add", { project: niche.name, items })
      state.status = data.status
      state.clearUrls = true
      setMsg(data.note || "Sources added.")
    } else if (act === "approve") {
      const data = await api("/api/approve", { short_id: draft.short_id })
      state.status = data.status
      setMsg(`Approved short ${draft.short_id}.`)
    } else if (act === "post" || act === "retry") {
      const platform = act === "retry" ? btn.getAttribute("data-platform") || "" : ""
      try {
        const data = await api("/api/post", { short_id: draft.short_id, platform })
        state.status = data.status
        setMsg(platform ? `Retried ${platform} for short ${draft.short_id}.` : `Posted short ${draft.short_id} now.`)
      } catch (err) {
        await load()
        throw err
      }
    } else if (act === "remove") {
      const data = await api("/api/queue/remove", { short_id: draft.short_id })
      state.status = data.status
      state.picks.short.delete(draft.short_id)
      setMsg(`Removed short ${draft.short_id}.`)
    } else if (act === "remove-source") {
      const data = await api("/api/sources/remove", { source_id: draft.short_id })
      state.status = data.status
      state.picks.source.delete(draft.short_id)
      setMsg(`Removed that video from the render queue.`)
    } else if (act === "remove-picked") {
      const kind = btn.getAttribute("data-kind") === "source" ? "source" : "short"
      const ids = [...state.picks[kind]]
      if (!ids.length) throw new Error("Select at least one.")
      for (const id of ids) {
        const data = kind === "source"
          ? await api("/api/sources/remove", { source_id: id })
          : await api("/api/queue/remove", { short_id: id })
        state.status = data.status
        state.picks[kind].delete(id)
      }
      setMsg(kind === "source" ? `Removed ${ids.length} videos.` : `Removed ${ids.length} shorts.`)
    } else if (act === "to-top" || act === "to-bottom") {
      const data = await api("/api/queue/order", { project: niche.name, ids: draft.ids })
      state.status = data.status
      setMsg(act === "to-top" ? "Moved to the top." : "Moved to the bottom.")
    } else if (act === "save-copy") {
      const data = await api("/api/copy", {
        short_id: draft.short_id,
        post_title: draft.title,
        post_description: draft.description,
        post_tags: draft.tagsText
          .split(",")
          .map((tag) => tag.trim())
          .filter(Boolean),
      })
      state.status = data.status
      state.copy = null
      state.editId = 0
      setMsg("Saved.")
    } else if (act === "skool-refresh") {
      state.skool = await api("/api/skool")
      setMsg("Skool refreshed.")
    } else if (act === "skool-generate") {
      const data = await api("/api/skool/generate", {})
      state.skool = data.skool
      setMsg(`Generated ${data.generated || 0} draft${data.generated === 1 ? "" : "s"}.`)
    } else if (act === "skool-regen") {
      const data = await api("/api/skool/generate", { piece_id: Number(btn.getAttribute("data-id") || 0) })
      state.skool = data.skool
      setMsg(data.errors?.length ? data.errors.join("; ") : "Draft regenerated.", Boolean(data.errors?.length))
    } else if (act === "skool-save") {
      const data = await api("/api/skool/save", {
        piece_id: Number(btn.getAttribute("data-id") || 0),
        title: app.querySelector("#skool_title")?.value || "",
        body: app.querySelector("#skool_body")?.value || "",
      })
      state.skool = data.skool
      state.skoolEdit = false
      setMsg("Speech saved.")
    } else if (act === "skool-post") {
      const pieceId = Number(btn.getAttribute("data-id") || 0)
      await api("/api/skool/ready", { piece_id: pieceId })
      const data = await api("/api/skool/place", { piece_id: pieceId })
      state.skool = data.skool
      setMsg(data.note || "Posted.")
    } else if (act === "skool-retry") {
      const data = await api("/api/skool/place", {
        piece_id: Number(btn.getAttribute("data-id") || 0),
        platform: btn.getAttribute("data-platform") || "",
      })
      state.skool = data.skool
      setMsg(data.note || "Retry finished.")
    } else if (act === "promo-refresh") {
      state.promo = await api("/api/promo")
      setMsg("Promo refreshed.")
    } else if (act === "promo-find") {
      const data = await api("/api/promo/find", {})
      state.promo = data.promo
      state.promoNotes = data.notes || []
      setMsg(
        data.notes?.length && !data.added ? data.notes[0] : `Found ${data.added || 0} new posts.`,
        Boolean(data.notes?.length && !data.added),
      )
    } else if (act === "promo-generate" || act === "promo-shuffle") {
      const data = await api("/api/promo/generate", {
        id: Number(btn.getAttribute("data-id") || 0),
        shuffle: act === "promo-shuffle",
      })
      state.promo = data.promo
      state.promoEdit = ""
      setMsg(data.errors?.length ? data.errors.join("; ") : `Drafted ${data.generated || 0}.`, Boolean(data.errors?.length))
    } else if (act === "promo-again") {
      const data = await api("/api/promo/generate", {
        id: Number(btn.getAttribute("data-id") || 0),
        key: btn.getAttribute("data-key") || "",
        instruction: promoNote,
      })
      state.promo = data.promo
      state.promoEdit = ""
      setMsg(data.errors?.length ? data.errors.join("; ") : "Comment rewritten.", Boolean(data.errors?.length))
    } else if (act === "promo-save") {
      const data = await api("/api/promo/save", {
        id: Number(btn.getAttribute("data-id") || 0),
        key: btn.getAttribute("data-key") || "",
        body: promoBody,
      })
      state.promo = data.promo
      state.promoEdit = ""
      setMsg("Comment saved.")
    } else if (act === "promo-dismiss") {
      const data = await api("/api/promo/dismiss", { id: Number(btn.getAttribute("data-id") || 0) })
      state.promo = data.promo
      if (state.promoEdit.startsWith(`${btn.getAttribute("data-id")}:`))       state.promoEdit = ""
      setMsg("Dismissed.")
    } else if (act === "learn-refresh") {
      state.learn = await api(`/api/learn?project=${encodeURIComponent(niche.name)}`)
      setMsg("Learn refreshed.")
    } else if (act === "learn-save") {
      const data = await api("/api/learn/settings", {
        project: niche.name,
        test_percent: Number(draft.learnTest),
        rotation_percent: Number(draft.learnRot),
      })
      state.learn = data.learn
      state.learnForm = null
      setMsg("Percents saved.")
    } else if (act === "learn-find") {
      const data = await api("/api/learn/find", { project: niche.name })
      state.learn = data.learn
      setMsg(data.note || "Outliers updated.")
    } else if (act === "learn-paste") {
      const data = await api("/api/learn/paste", { project: niche.name, url: draft.learnUrl })
      state.learn = data.learn
      state.learnForm = { ...(state.learnForm || {}), url: "" }
      setMsg(data.slug ? `Draft ${data.slug} saved.` : "Measured.")
    } else if (act === "learn-pull") {
      const data = await api("/api/learn/pull", { project: niche.name })
      state.learn = data.learn
      setMsg(data.note || "Queued videos measured.")
    } else if (act === "learn-mark") {
      const data = await api("/api/learn/mark", {
        project: niche.name,
        id: Number(btn.getAttribute("data-id") || 0),
        status: btn.getAttribute("data-status") || "",
      })
      state.learn = data.learn
      setMsg("Study list updated.")
    } else if (act === "learn-pool") {
      const data = await api("/api/learn/pool", {
        project: niche.name,
        slug: btn.getAttribute("data-slug") || "",
        pool: btn.getAttribute("data-pool") || "",
        lesson: draft.learnLesson,
      })
      state.learn = data.learn
      setMsg(data.note || "Strategy updated.")
    } else if (act === "learn-sheet") {
      const data = await api("/api/learn/sheet", { project: niche.name })
      state.learn = data.learn
      setMsg(data.note || "Sheet updated.", !data.ok)
    } else if (act === "learn-inventory") {
      state.learn = await api("/api/learn/inventory", { project: niche.name })
      setMsg(state.learn.inventory_note || "Inventory refreshed.", Boolean(state.learn.inventory_note && !(state.learn.skills || []).length && !(state.learn.catalog || []).length))
    } else if (act === "learn-block") {
      const data = await api("/api/learn/block", {
        project: niche.name,
        name: btn.getAttribute("data-name") || "",
        title: btn.getAttribute("data-title") || "",
        description: btn.getAttribute("data-description") || "",
      })
      state.learn = data.learn
      setMsg(data.slug ? `Draft ${data.slug} saved.` : "Draft saved.")
    }
  } catch (err) {
    const text = String(err.message || err)
    if (/already running/i.test(text)) {
      try {
        const data = await api("/api/render")
        if (data.on) state.progress = data
      } catch {
        /* keep the meter that is already on screen */
      }
      setMsg("A render is already running.")
    } else {
      setMsg(text, true)
    }
  } finally {
    state.busy = false
    render()
  }
}

async function load() {
  const data = await api("/api/status")
  state.status = data
  if (!state.niche && data.niches?.length) state.niche = data.niches[0].name
  try {
    const progress = await api("/api/render")
    if (progress.on) state.progress = progress
  } catch {
    /* status still draws if the meter read fails */
  }
  try {
    state.skool = await api("/api/skool")
  } catch {
    /* Skool page can refresh on its own */
  }
  if (location.hash === "#promo") {
    try {
      state.promo = await api("/api/promo")
    } catch {
      /* Promo page can refresh on its own */
    }
  }
  if (location.hash === "#learn" && state.niche) {
    try {
      state.learn = await api(`/api/learn?project=${encodeURIComponent(state.niche)}`)
    } catch {
      /* Learn page can refresh on its own */
    }
  }
}

window.addEventListener("hashchange", () => {
  state.jump = location.hash && location.hash !== "#past"
  if (location.hash === "#skool" && !state.skool) {
    api("/api/skool")
      .then((data) => {
        state.skool = data
        render()
      })
      .catch((err) => {
        setMsg(String(err.message || err), true)
        render()
      })
    return
  }
  if (location.hash === "#promo" && !state.promo) {
    api("/api/promo")
      .then((data) => {
        state.promo = data
        render()
      })
      .catch((err) => {
        setMsg(String(err.message || err), true)
        render()
      })
    return
  }
  if (location.hash === "#learn") {
    const name = currentNiche()?.name || state.niche
    if (!name) {
      render()
      return
    }
    api(`/api/learn?project=${encodeURIComponent(name)}`)
      .then((data) => {
        state.learn = data
        render()
      })
      .catch((err) => {
        setMsg(String(err.message || err), true)
        render()
      })
    return
  }
  render()
})

setInterval(async () => {
  try {
    const data = await api("/api/render")
    if (data.on) state.progress = data
    else if (!state.busy && state.progress?.on) {
      state.progress = null
      const status = await api("/api/status")
      state.status = status
      state.refreshed = Date.now()
      render()
      return
    }
    const lab = app.querySelector(".desk__meter-label")
    const bar = app.querySelector(".desk__meter-track span")
    const track = app.querySelector(".desk__meter-track")
    if ((data.on || state.busy) && lab && bar && data.label) {
      const file = String(data.label || "").match(/(\d+(?:\.\d+)?)%\s*$/)
      const shown = file ? Math.round(Number(file[1])) : data.pct || 0
      lab.textContent = file ? data.label : `${data.label} ${data.pct || 0}%`
      bar.style.width = `${shown}%`
      if (track) track.setAttribute("aria-valuenow", String(shown))
    }
    if (!state.busy && !app.contains(document.activeElement) && Date.now() - (state.refreshed || 0) > 30000) {
      state.refreshed = Date.now()
      const status = await api("/api/status")
      const sig = (payload) =>
        (payload?.niches || [])
          .map(
            (n) =>
              `${n.ready}:${(n.shorts || []).map((s) => `${s.id}${s.status}${(s.platforms || []).map((p) => p.state).join("")}`).join(",")}:${(n.queued_sources || []).map((s) => `${s.id}${s.made}${s.status}`).join(",")}`,
          )
          .join("|")
      if (sig(status) !== sig(state.status)) {
        state.status = status
        render()
      }
    }
  } catch {
    /* the bar keeps the last reading */
  }
}, 1000)

load()
  .then(() => {
    setMsg("")
    render()
  })
  .catch((err) => {
    setMsg(String(err.message || err), true)
    render()
  })
