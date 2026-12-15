"use strict";

const fs = require("node:fs");
const path = require("node:path");

const API_VERSION = "2022-11-28";
const STATE_MARKER = "<!-- ap-eye-review-router-state:";
const BOT_LOGIN = "github-actions[bot]";

function globToRegExp(pattern) {
  let source = "^";
  for (let index = 0; index < pattern.length; index += 1) {
    const character = pattern[index];
    if (character === "*") {
      if (pattern[index + 1] === "*") {
        source += ".*";
        index += 1;
      } else {
        source += "[^/]*";
      }
    } else if (character === "?") {
      source += "[^/]";
    } else {
      source += character.replace(/[\\^$+.()|[\]{}]/g, "\\$&");
    }
  }
  return new RegExp(`${source}$`);
}

function matchesPath(filePath, pattern) {
  return globToRegExp(pattern).test(filePath.replaceAll("\\", "/"));
}

function unique(values) {
  return [...new Set(values)];
}

function reviewerCandidates(files, config, author) {
  const fileNames = files.map((file) => (typeof file === "string" ? file : file.filename));
  const routed = [];
  for (const route of config.routes || []) {
    if (fileNames.some((file) => (route.paths || []).some((pattern) => matchesPath(file, pattern)))) {
      routed.push(...(route.reviewers || []));
    }
  }

  const authorLogin = author.toLowerCase();
  return unique([...routed, ...(config.fallbackReviewers || [])]).filter(
    (reviewer) => reviewer.toLowerCase() !== authorLogin,
  );
}

function chooseReviewer(candidates, loads, maxActiveReviews, excluded = []) {
  const excludedLogins = new Set(excluded.map((login) => login.toLowerCase()));
  return candidates
    .map((login, order) => ({ login, order, load: loads.get(login.toLowerCase()) || 0 }))
    .filter(({ login, load }) => !excludedLogins.has(login.toLowerCase()) && load < maxActiveReviews)
    .sort((left, right) => left.load - right.load || left.order - right.order)[0]?.login || null;
}

function latestReviewStates(reviews) {
  const latest = new Map();
  const sorted = [...reviews].sort(
    (left, right) => new Date(left.submitted_at || 0) - new Date(right.submitted_at || 0),
  );
  for (const review of sorted) {
    const login = review.user?.login?.toLowerCase();
    if (login) latest.set(login, review);
  }
  return latest;
}

function hasCurrentApproval(reviews, headSha) {
  return reviews.some(
    (review) => review.state === "APPROVED" && review.commit_id === headSha,
  );
}

function hasBlockingChangeRequest(reviews) {
  const decisiveReviews = reviews.filter((review) =>
    ["APPROVED", "CHANGES_REQUESTED", "DISMISSED"].includes(review.state),
  );
  return [...latestReviewStates(decisiveReviews).values()].some(
    (review) => review.state === "CHANGES_REQUESTED",
  );
}

function reviewerResponded(reviews, reviewer, assignedAt) {
  const assignedTime = new Date(assignedAt).getTime();
  return reviews.some((review) => {
    if (review.user?.login?.toLowerCase() !== reviewer.toLowerCase()) return false;
    if (!review.submitted_at) return false;
    return new Date(review.submitted_at).getTime() >= assignedTime;
  });
}

function requiredChecksPassed(checkRuns, requiredChecks) {
  const latestByName = new Map();
  for (const run of checkRuns) {
    const previous = latestByName.get(run.name);
    const runTime = new Date(run.completed_at || run.started_at || run.created_at || 0).getTime();
    const previousTime = previous
      ? new Date(previous.completed_at || previous.started_at || previous.created_at || 0).getTime()
      : -1;
    if (!previous || runTime >= previousTime) latestByName.set(run.name, run);
  }
  return requiredChecks.every((name) => {
    const run = latestByName.get(name);
    return run?.status === "completed" && run?.conclusion === "success";
  });
}

function eligiblePullRequest({ pull, repository, reviews, checkRuns, config }) {
  if (pull.draft) return { eligible: false, reason: "draft" };
  if (pull.base?.ref !== config.targetBranch) return { eligible: false, reason: "wrong-base" };
  if (pull.head?.repo?.full_name?.toLowerCase() !== repository.toLowerCase()) {
    return { eligible: false, reason: "fork" };
  }
  if (
    pull.mergeable !== true ||
    pull.mergeable_state === "dirty" ||
    pull.mergeable_state === "unknown"
  ) {
    return { eligible: false, reason: pull.mergeable === null ? "mergeability-unknown" : "conflict" };
  }
  if (!requiredChecksPassed(checkRuns, config.requiredChecks || [])) {
    return { eligible: false, reason: "checks" };
  }
  if (hasCurrentApproval(reviews, pull.head.sha)) {
    return { eligible: false, reason: "approved" };
  }
  if (hasBlockingChangeRequest(reviews)) {
    return { eligible: false, reason: "changes-requested" };
  }
  return { eligible: true, reason: "ready" };
}

function handoffReferenceTime(assignedAt, lastCommitAt) {
  return new Date(Math.max(new Date(assignedAt).getTime(), new Date(lastCommitAt).getTime()));
}

function shouldHandoff({ now, assignedAt, lastCommitAt, slaHours, responded, handoffCount }) {
  if (responded || handoffCount >= 1) return false;
  const deadline = handoffReferenceTime(assignedAt, lastCommitAt).getTime() + slaHours * 60 * 60 * 1000;
  return new Date(now).getTime() >= deadline;
}

function parseStateComment(comments) {
  for (const comment of comments) {
    if (comment.user?.login !== BOT_LOGIN || !comment.body?.includes(STATE_MARKER)) continue;
    const start = comment.body.indexOf(STATE_MARKER) + STATE_MARKER.length;
    const end = comment.body.indexOf(" -->", start);
    if (end === -1) continue;
    try {
      return { comment, state: JSON.parse(comment.body.slice(start, end)) };
    } catch {
      continue;
    }
  }
  return null;
}

function stateCommentBody(state) {
  if (state.pausedAt) {
    return [
      "자동 리뷰 대기 시간을 멈췄어요.",
      "",
      `1. 현재 사유는 \`${state.pauseReason}\`예요.`,
      "2. PR이 다시 리뷰 가능한 상태가 되면 24시간 기한을 새로 시작해요.",
      "",
      `${STATE_MARKER}${JSON.stringify(state)} -->`,
    ].join("\n");
  }
  const deadline = new Date(
    handoffReferenceTime(state.assignedAt, state.lastCommitAt).getTime() + state.slaHours * 60 * 60 * 1000,
  ).toISOString();
  const lines = state.handoffCount === 0
    ? [
        "자동 리뷰 배정 상태예요.",
        "",
        `1. 주 리뷰어는 @${state.primary}예요.`,
        `2. 백업 리뷰어는 @${state.backup}예요.`,
        `3. 첫 리뷰 기한은 ${deadline}예요. 새 커밋이 올라오면 기한을 다시 계산해요.`,
      ]
    : [
        "자동 리뷰 인계 상태예요.",
        "",
        `1. @${state.primary}의 24시간 기한이 지나 @${state.backup}에게 한 번 인계했어요.`,
        "2. 백업 이후에는 자동으로 다시 돌리지 않아요. 필요하면 팀이 직접 조정해요.",
      ];
  lines.push("", `${STATE_MARKER}${JSON.stringify(state)} -->`);
  return lines.join("\n");
}

function reviewRequestTime(events, reviewer) {
  const times = events
    .filter(
      (event) =>
        event.event === "review_requested" &&
        event.requested_reviewer?.login?.toLowerCase() === reviewer.toLowerCase(),
    )
    .map((event) => new Date(event.created_at).getTime())
    .filter(Number.isFinite);
  return times.length ? new Date(Math.max(...times)).toISOString() : null;
}

class GitHubApi {
  constructor(token, repository) {
    this.token = token;
    [this.owner, this.repo] = repository.split("/");
    if (!this.owner || !this.repo) throw new Error(`invalid GITHUB_REPOSITORY: ${repository}`);
  }

  async request(method, endpoint, body) {
    const response = await fetch(`https://api.github.com${endpoint}`, {
      method,
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${this.token}`,
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": "ap-eye-review-router",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) {
      const detail = await response.text();
      throw new Error(`${method} ${endpoint} failed (${response.status}): ${detail}`);
    }
    if (response.status === 204) return null;
    return response.json();
  }

  async paginate(endpoint) {
    const separator = endpoint.includes("?") ? "&" : "?";
    const items = [];
    for (let page = 1; ; page += 1) {
      const batch = await this.request("GET", `${endpoint}${separator}per_page=100&page=${page}`);
      items.push(...batch);
      if (batch.length < 100) return items;
    }
  }

  repoPath(suffix) {
    return `/repos/${this.owner}/${this.repo}${suffix}`;
  }

  listOpenPulls(base) {
    return this.paginate(this.repoPath(`/pulls?state=open&base=${encodeURIComponent(base)}`));
  }

  getPull(number) {
    return this.request("GET", this.repoPath(`/pulls/${number}`));
  }

  listFiles(number) {
    return this.paginate(this.repoPath(`/pulls/${number}/files`));
  }

  listReviews(number) {
    return this.paginate(this.repoPath(`/pulls/${number}/reviews`));
  }

  listCheckRuns(sha) {
    return this.request("GET", this.repoPath(`/commits/${sha}/check-runs?per_page=100`)).then(
      (response) => response.check_runs,
    );
  }

  listPullCommits(number) {
    return this.paginate(this.repoPath(`/pulls/${number}/commits`));
  }

  listComments(number) {
    return this.paginate(this.repoPath(`/issues/${number}/comments`));
  }

  listEvents(number) {
    return this.paginate(this.repoPath(`/issues/${number}/events`));
  }

  requestReviewer(number, reviewer) {
    return this.request("POST", this.repoPath(`/pulls/${number}/requested_reviewers`), {
      reviewers: [reviewer],
    });
  }

  removeReviewer(number, reviewer) {
    return this.request("DELETE", this.repoPath(`/pulls/${number}/requested_reviewers`), {
      reviewers: [reviewer],
    });
  }

  createComment(number, body) {
    return this.request("POST", this.repoPath(`/issues/${number}/comments`), { body });
  }

  updateComment(commentId, body) {
    return this.request("PATCH", this.repoPath(`/issues/comments/${commentId}`), { body });
  }
}

function requestedReviewerLoads(pulls) {
  const loads = new Map();
  for (const pull of pulls) {
    if (pull.draft) continue;
    for (const reviewer of pull.requested_reviewers || []) {
      const login = reviewer.login.toLowerCase();
      loads.set(login, (loads.get(login) || 0) + 1);
    }
  }
  return loads;
}

function lastCommitAt(commits, pull) {
  const commit = commits.at(-1);
  return (
    commit?.commit?.committer?.date ||
    commit?.commit?.author?.date ||
    pull.updated_at ||
    new Date().toISOString()
  );
}

async function upsertStateComment(api, number, parsed, state) {
  const body = stateCommentBody(state);
  if (parsed) {
    if (parsed.comment.body === body) return parsed.comment;
    return api.updateComment(parsed.comment.id, body);
  }
  return api.createComment(number, body);
}

async function routePull({ api, pullSummary, repository, config, loads, now }) {
  const number = pullSummary.number;
  const [pull, files, reviews, comments, events, commits] = await Promise.all([
    api.getPull(number),
    api.listFiles(number),
    api.listReviews(number),
    api.listComments(number),
    api.listEvents(number),
    api.listPullCommits(number),
  ]);
  const checkRuns = await api.listCheckRuns(pull.head.sha);
  const parsed = parseStateComment(comments);
  const commitTime = lastCommitAt(commits, pull);
  const eligibility = eligiblePullRequest({ pull, repository, reviews, checkRuns, config });
  if (!eligibility.eligible) {
    const pausableReasons = new Set([
      "draft",
      "mergeability-unknown",
      "conflict",
      "checks",
      "changes-requested",
    ]);
    if (parsed && pausableReasons.has(eligibility.reason) && !parsed.state.pausedAt) {
      parsed.state.pausedAt = now.toISOString();
      parsed.state.pauseReason = eligibility.reason;
      parsed.state.lastCommitAt = commitTime;
      parsed.state.headSha = pull.head.sha;
      await upsertStateComment(api, number, parsed, parsed.state);
    }
    console.log(`#${number}: skipped (${eligibility.reason})`);
    return { action: "skipped", reason: eligibility.reason };
  }

  const author = pull.user.login;
  const candidates = reviewerCandidates(files, config, author);
  const requested = (pull.requested_reviewers || []).map((reviewer) => reviewer.login);

  if (!parsed) {
    if (requested.length > 1) {
      console.log(`#${number}: skipped (multiple manual review requests)`);
      return { action: "skipped", reason: "multiple-reviewers" };
    }

    let primary = requested[0] || chooseReviewer(
      candidates,
      loads,
      config.maxActiveReviews,
    );
    if (!primary) {
      console.log(`#${number}: no reviewer has capacity`);
      return { action: "skipped", reason: "capacity" };
    }
    const prospectiveLoads = new Map(loads);
    if (!requested.length) {
      const key = primary.toLowerCase();
      prospectiveLoads.set(key, (prospectiveLoads.get(key) || 0) + 1);
    }
    const backup = chooseReviewer(
      candidates,
      prospectiveLoads,
      Number.POSITIVE_INFINITY,
      [primary],
    );
    if (!backup) {
      console.log(`#${number}: no backup reviewer has capacity`);
      return { action: "skipped", reason: "backup-capacity" };
    }
    if (!requested.length) {
      await api.requestReviewer(number, primary);
      const key = primary.toLowerCase();
      loads.set(key, (loads.get(key) || 0) + 1);
    }

    const assignedAt = requested.length
      ? reviewRequestTime(events, primary) || now.toISOString()
      : now.toISOString();
    const state = {
      version: 1,
      primary,
      backup,
      assignedAt,
      lastCommitAt: commitTime,
      slaHours: config.slaHours,
      handoffCount: 0,
      headSha: pull.head.sha,
    };
    await upsertStateComment(api, number, null, state);
    console.log(`#${number}: assigned @${primary}, backup @${backup}`);
    return { action: "assigned", primary, backup };
  }

  const state = parsed.state;
  const wasPaused = Boolean(state.pausedAt);
  const headChanged = state.headSha !== pull.head.sha;
  const currentReviewer = state.handoffCount > 0 ? state.backup : state.primary;
  const primaryRequested = requested.some(
    (login) => login.toLowerCase() === state.primary.toLowerCase(),
  );
  const backupRequested = requested.some(
    (login) => login.toLowerCase() === state.backup.toLowerCase(),
  );
  if (!primaryRequested && backupRequested && state.handoffCount === 0) {
    state.handoffCount = 1;
    state.handedOffAt = reviewRequestTime(events, state.backup) || now.toISOString();
    state.lastCommitAt = commitTime;
    state.headSha = pull.head.sha;
    delete state.pausedAt;
    delete state.pauseReason;
    await upsertStateComment(api, number, parsed, state);
    console.log(`#${number}: reconciled completed handoff to @${state.backup}`);
    return { action: "reconciled", reviewer: state.backup };
  }
  if ((state.handoffCount === 0 && backupRequested) || (state.handoffCount > 0 && primaryRequested)) {
    console.log(`#${number}: reviewer requests changed manually; no automatic action`);
    return { action: "skipped", reason: "manual-change" };
  }

  let currentRequested = state.handoffCount > 0 ? backupRequested : primaryRequested;
  if (!currentRequested && (wasPaused || headChanged)) {
    const currentLoad = loads.get(currentReviewer.toLowerCase()) || 0;
    if (currentLoad >= config.maxActiveReviews) {
      state.pausedAt ||= now.toISOString();
      state.pauseReason = "reviewer-capacity";
      await upsertStateComment(api, number, parsed, state);
      console.log(`#${number}: @${currentReviewer} has no capacity to resume review`);
      return { action: "skipped", reason: "reviewer-capacity" };
    }
    await api.requestReviewer(number, currentReviewer);
    loads.set(currentReviewer.toLowerCase(), currentLoad + 1);
    currentRequested = true;
  }
  if (!currentRequested) {
    console.log(`#${number}: reviewer request changed manually; no automatic action`);
    return { action: "skipped", reason: "manual-change" };
  }

  if (wasPaused || (!primaryRequested && !backupRequested)) {
    state.assignedAt = now.toISOString();
    if (state.handoffCount > 0) state.handedOffAt = now.toISOString();
    delete state.pausedAt;
    delete state.pauseReason;
  }
  state.lastCommitAt = commitTime;
  state.headSha = pull.head.sha;
  const currentAssignmentAt = state.handoffCount > 0 ? state.handedOffAt : state.assignedAt;
  const responseReference = handoffReferenceTime(currentAssignmentAt, commitTime).toISOString();
  if (reviewerResponded(reviews, currentReviewer, responseReference)) {
    console.log(`#${number}: @${currentReviewer} submitted a review`);
    return { action: "responded", reviewer: currentReviewer };
  }
  if (
    !shouldHandoff({
      now,
      assignedAt: state.assignedAt,
      lastCommitAt: commitTime,
      slaHours: state.slaHours,
      responded: false,
      handoffCount: state.handoffCount,
    })
  ) {
    console.log(`#${number}: waiting for @${currentReviewer}`);
    await upsertStateComment(api, number, parsed, state);
    return { action: "waiting", reviewer: currentReviewer };
  }

  const backupLoad = loads.get(state.backup.toLowerCase()) || 0;
  if (backupLoad >= config.maxActiveReviews) {
    console.log(`#${number}: backup @${state.backup} has no capacity`);
    return { action: "skipped", reason: "backup-capacity" };
  }

  await api.requestReviewer(number, state.backup);
  try {
    await api.removeReviewer(number, state.primary);
  } catch (error) {
    try {
      await api.removeReviewer(number, state.backup);
    } catch (rollbackError) {
      console.error(`#${number}: failed to roll back backup request: ${rollbackError.message}`);
    }
    throw error;
  }
  loads.set(state.primary.toLowerCase(), Math.max(0, (loads.get(state.primary.toLowerCase()) || 1) - 1));
  loads.set(state.backup.toLowerCase(), backupLoad + 1);
  state.handoffCount = 1;
  state.handedOffAt = now.toISOString();
  await upsertStateComment(api, number, parsed, state);
  console.log(`#${number}: handed off @${state.primary} -> @${state.backup}`);
  return { action: "handed-off", primary: state.primary, backup: state.backup };
}

async function main() {
  const token = process.env.GITHUB_TOKEN;
  const repository = process.env.GITHUB_REPOSITORY;
  if (!token) throw new Error("GITHUB_TOKEN is required");
  if (!repository) throw new Error("GITHUB_REPOSITORY is required");

  const configPath = path.resolve(__dirname, "..", "review-routing.json");
  const config = JSON.parse(fs.readFileSync(configPath, "utf8"));
  const api = new GitHubApi(token, repository);
  const pulls = await api.listOpenPulls(config.targetBranch);
  const loads = requestedReviewerLoads(pulls);
  const now = new Date();

  for (const pull of pulls) {
    try {
      await routePull({ api, pullSummary: pull, repository, config, loads, now });
    } catch (error) {
      console.error(`#${pull.number}: ${error.stack || error.message}`);
      process.exitCode = 1;
    }
  }
}

module.exports = {
  STATE_MARKER,
  chooseReviewer,
  eligiblePullRequest,
  globToRegExp,
  handoffReferenceTime,
  hasBlockingChangeRequest,
  hasCurrentApproval,
  latestReviewStates,
  matchesPath,
  parseStateComment,
  requestedReviewerLoads,
  requiredChecksPassed,
  reviewerCandidates,
  reviewerResponded,
  reviewRequestTime,
  routePull,
  shouldHandoff,
  stateCommentBody,
};

if (require.main === module) {
  main().catch((error) => {
    console.error(error.stack || error.message);
    process.exitCode = 1;
  });
}
