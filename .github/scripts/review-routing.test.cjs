"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const {
  chooseReviewer,
  eligiblePullRequest,
  matchesPath,
  parseStateComment,
  requestedReviewerLoads,
  requiredChecksPassed,
  reviewerCandidates,
  reviewerResponded,
  routePull,
  shouldHandoff,
  stateCommentBody,
} = require("./review-routing.cjs");

const config = {
  targetBranch: "develop",
  slaHours: 24,
  maxActiveReviews: 2,
  requiredChecks: ["Python and UI tests", "PostgreSQL integration tests"],
  fallbackReviewers: ["alice", "bob", "carol"],
  routes: [
    { paths: ["src/ap_eye/screening/**"], reviewers: ["bob", "alice"] },
    { paths: ["docs/**", "src/ap_eye/ops/ownership*.py"], reviewers: ["carol", "bob"] },
  ],
};

function successfulChecks() {
  return config.requiredChecks.map((name) => ({
    name,
    status: "completed",
    conclusion: "success",
    completed_at: "2026-12-14T01:00:00Z",
  }));
}

function readyPull(overrides = {}) {
  return {
    draft: false,
    base: { ref: "develop" },
    head: { sha: "head", repo: { full_name: "AP-EYE/workspace" } },
    mergeable: true,
    mergeable_state: "blocked",
    ...overrides,
  };
}

test("glob matcher supports recursive and filename wildcards", () => {
  assert.equal(matchesPath("src/ap_eye/screening/prefilter.py", "src/ap_eye/screening/**"), true);
  assert.equal(matchesPath("src/ap_eye/ops/ownership_settings.py", "src/ap_eye/ops/ownership*.py"), true);
  assert.equal(matchesPath("src/ap_eye/ops/server.py", "src/ap_eye/ops/ownership*.py"), false);
});

test("route candidates prefer matching area and exclude the author", () => {
  const candidates = reviewerCandidates(
    [{ filename: "src/ap_eye/screening/prefilter.py" }],
    config,
    "bob",
  );
  assert.deepEqual(candidates, ["alice", "carol"]);
});

test("fallback candidates are used when no route matches", () => {
  const candidates = reviewerCandidates([{ filename: "README.md" }], config, "alice");
  assert.deepEqual(candidates, ["bob", "carol"]);
});

test("reviewer selection uses lowest load and configured order", () => {
  const loads = new Map([
    ["alice", 1],
    ["bob", 0],
    ["carol", 0],
  ]);
  assert.equal(chooseReviewer(["alice", "bob", "carol"], loads, 2), "bob");
  assert.equal(chooseReviewer(["alice", "bob", "carol"], loads, 2, ["bob"]), "carol");
});

test("reviewer selection respects the active request limit", () => {
  const loads = new Map([
    ["alice", 2],
    ["bob", 2],
  ]);
  assert.equal(chooseReviewer(["alice", "bob"], loads, 2), null);
});

test("requested reviewer loads ignore draft pull requests", () => {
  const loads = requestedReviewerLoads([
    { draft: false, requested_reviewers: [{ login: "Alice" }] },
    { draft: true, requested_reviewers: [{ login: "Alice" }] },
  ]);
  assert.equal(loads.get("alice"), 1);
});

test("required checks use the latest run for each exact name", () => {
  const checks = successfulChecks();
  checks.push({
    name: "Python and UI tests",
    status: "completed",
    conclusion: "failure",
    completed_at: "2026-12-14T00:00:00Z",
  });
  assert.equal(requiredChecksPassed(checks, config.requiredChecks), true);
  checks.push({
    name: "PostgreSQL integration tests",
    status: "completed",
    conclusion: "failure",
    completed_at: "2026-12-14T02:00:00Z",
  });
  assert.equal(requiredChecksPassed(checks, config.requiredChecks), false);
});

test("eligible pull accepts blocked merge state when the only blocker can be review", () => {
  assert.deepEqual(
    eligiblePullRequest({
      pull: readyPull(),
      repository: "AP-EYE/workspace",
      reviews: [],
      checkRuns: successfulChecks(),
      config,
    }),
    { eligible: true, reason: "ready" },
  );
});

test("draft, fork, conflict, incomplete CI, approval and change request are excluded", () => {
  const base = {
    repository: "AP-EYE/workspace",
    reviews: [],
    checkRuns: successfulChecks(),
    config,
  };
  assert.equal(eligiblePullRequest({ ...base, pull: readyPull({ draft: true }) }).reason, "draft");
  assert.equal(
    eligiblePullRequest({
      ...base,
      pull: readyPull({ head: { sha: "head", repo: { full_name: "fork/repo" } } }),
    }).reason,
    "fork",
  );
  assert.equal(eligiblePullRequest({ ...base, pull: readyPull({ mergeable: false }) }).reason, "conflict");
  assert.equal(
    eligiblePullRequest({ ...base, pull: readyPull({ mergeable_state: "unknown" }) }).reason,
    "conflict",
  );
  assert.equal(eligiblePullRequest({ ...base, pull: readyPull(), checkRuns: [] }).reason, "checks");
  assert.equal(
    eligiblePullRequest({
      ...base,
      pull: readyPull(),
      reviews: [{ state: "APPROVED", commit_id: "head", user: { login: "alice" } }],
    }).reason,
    "approved",
  );
  assert.equal(
    eligiblePullRequest({
      ...base,
      pull: readyPull(),
      reviews: [
        {
          state: "CHANGES_REQUESTED",
          submitted_at: "2026-12-14T00:00:00Z",
          user: { login: "alice" },
        },
      ],
    }).reason,
    "changes-requested",
  );
});

test("a later approval clears the same reviewer's change request", () => {
  const result = eligiblePullRequest({
    pull: readyPull({ head: { sha: "new-head", repo: { full_name: "AP-EYE/workspace" } } }),
    repository: "AP-EYE/workspace",
    checkRuns: successfulChecks(),
    config,
    reviews: [
      {
        state: "CHANGES_REQUESTED",
        submitted_at: "2026-12-14T00:00:00Z",
        user: { login: "alice" },
      },
      {
        state: "APPROVED",
        commit_id: "old-head",
        submitted_at: "2026-12-14T01:00:00Z",
        user: { login: "alice" },
      },
    ],
  });
  assert.deepEqual(result, { eligible: true, reason: "ready" });
});

test("a comment does not clear an earlier change request", () => {
  const result = eligiblePullRequest({
    pull: readyPull(),
    repository: "AP-EYE/workspace",
    checkRuns: successfulChecks(),
    config,
    reviews: [
      {
        state: "CHANGES_REQUESTED",
        submitted_at: "2026-12-14T00:00:00Z",
        user: { login: "alice" },
      },
      {
        state: "COMMENTED",
        submitted_at: "2026-12-14T01:00:00Z",
        user: { login: "alice" },
      },
    ],
  });
  assert.deepEqual(result, { eligible: false, reason: "changes-requested" });
});

test("new commits reset the 24 hour handoff clock", () => {
  const common = {
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-13T12:00:00Z",
    slaHours: 24,
    responded: false,
    handoffCount: 0,
  };
  assert.equal(shouldHandoff({ ...common, now: "2026-12-14T11:59:59Z" }), false);
  assert.equal(shouldHandoff({ ...common, now: "2026-12-14T12:00:00Z" }), true);
});

test("submitted review and completed handoff prevent another rotation", () => {
  const base = {
    now: "2026-12-15T00:00:00Z",
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-12T00:00:00Z",
    slaHours: 24,
  };
  assert.equal(shouldHandoff({ ...base, responded: true, handoffCount: 0 }), false);
  assert.equal(shouldHandoff({ ...base, responded: false, handoffCount: 1 }), false);
});

test("review response must be from the requested reviewer after assignment", () => {
  const reviews = [
    { user: { login: "alice" }, submitted_at: "2026-12-13T23:00:00Z", state: "COMMENTED" },
    { user: { login: "bob" }, submitted_at: "2026-12-14T01:00:00Z", state: "COMMENTED" },
  ];
  assert.equal(reviewerResponded(reviews, "alice", "2026-12-14T00:00:00Z"), false);
  assert.equal(reviewerResponded(reviews, "bob", "2026-12-14T00:00:00Z"), true);
});

test("state comment is transparent and round-trips for the bot", () => {
  const state = {
    version: 1,
    primary: "alice",
    backup: "bob",
    assignedAt: "2026-12-14T00:00:00Z",
    lastCommitAt: "2026-12-14T00:00:00Z",
    slaHours: 24,
    handoffCount: 0,
    headSha: "head",
  };
  const body = stateCommentBody(state);
  assert.match(body, /주 리뷰어는 @alice/);
  const parsed = parseStateComment([
    { id: 1, user: { login: "someone" }, body },
    { id: 2, user: { login: "github-actions\[bot\]" }, body },
  ]);
  assert.equal(parsed.comment.id, 2);
  assert.deepEqual(parsed.state, state);
});

function fakeApi(overrides = {}) {
  const calls = [];
  const pull = readyPull({
    number: 7,
    user: { login: "author" },
    requested_reviewers: [],
    updated_at: "2026-12-14T00:00:00Z",
  });
  return {
    calls,
    getPull: async () => overrides.pull || pull,
    listFiles: async () => overrides.files || [{ filename: "docs/research/result.md" }],
    listReviews: async () => overrides.reviews || [],
    listComments: async () => overrides.comments || [],
    listEvents: async () => overrides.events || [],
    listPullCommits: async () =>
      overrides.commits || [{ commit: { committer: { date: "2026-12-14T00:00:00Z" } } }],
    listCheckRuns: async () => overrides.checkRuns || successfulChecks(),
    requestReviewer: async (_number, reviewer) => {
      calls.push(["request", reviewer]);
      if (overrides.requestError) throw overrides.requestError;
    },
    removeReviewer: async (_number, reviewer) => {
      calls.push(["remove", reviewer]);
      if (overrides.removeError && reviewer === overrides.removeError.reviewer) {
        throw overrides.removeError.error;
      }
    },
    createComment: async (_number, body) => calls.push(["create-comment", body]),
    updateComment: async (_commentId, body) => calls.push(["update-comment", body]),
  };
}

test("route assigns one primary and records one backup", async () => {
  const api = fakeApi();
  const result = await routePull({
    api,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map(),
    now: new Date("2026-12-14T02:00:00Z"),
  });
  assert.deepEqual(result, { action: "assigned", primary: "carol", backup: "bob" });
  assert.deepEqual(api.calls[0], ["request", "carol"]);
  assert.equal(api.calls.filter(([action]) => action === "request").length, 1);
  assert.match(api.calls[1][1], /백업 리뷰어는 @bob/);
});

test("route hands off once after the deadline and never rotates the backup", async () => {
  const state = {
    version: 1,
    primary: "alice",
    backup: "bob",
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-12T00:00:00Z",
    slaHours: 24,
    handoffCount: 0,
    headSha: "head",
  };
  const firstApi = fakeApi({
    pull: readyPull({
      number: 7,
      user: { login: "author" },
      requested_reviewers: [{ login: "alice" }],
      updated_at: "2026-12-12T00:00:00Z",
    }),
    comments: [
      { id: 9, user: { login: "github-actions[bot]" }, body: stateCommentBody(state) },
    ],
    commits: [{ commit: { committer: { date: "2026-12-12T00:00:00Z" } } }],
  });
  const first = await routePull({
    api: firstApi,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map([["alice", 1]]),
    now: new Date("2026-12-14T00:00:00Z"),
  });
  assert.deepEqual(first, { action: "handed-off", primary: "alice", backup: "bob" });
  assert.deepEqual(firstApi.calls.slice(0, 2), [
    ["request", "bob"],
    ["remove", "alice"],
  ]);

  const handedOffState = { ...state, handoffCount: 1, handedOffAt: "2026-12-14T00:00:00.000Z" };
  const secondApi = fakeApi({
    pull: readyPull({
      number: 7,
      user: { login: "author" },
      requested_reviewers: [{ login: "bob" }],
      updated_at: "2026-12-12T00:00:00Z",
    }),
    comments: [
      {
        id: 9,
        user: { login: "github-actions[bot]" },
        body: stateCommentBody(handedOffState),
      },
    ],
    commits: [{ commit: { committer: { date: "2026-12-12T00:00:00Z" } } }],
  });
  const second = await routePull({
    api: secondApi,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map([["bob", 1]]),
    now: new Date("2026-12-16T00:00:00Z"),
  });
  assert.deepEqual(second, { action: "waiting", reviewer: "bob" });
  assert.equal(secondApi.calls.some(([action]) => action === "request"), false);
  assert.equal(secondApi.calls.some(([action]) => action === "remove"), false);
});

test("failed backup request never removes the primary reviewer", async () => {
  const state = {
    version: 1,
    primary: "alice",
    backup: "bob",
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-12T00:00:00Z",
    slaHours: 24,
    handoffCount: 0,
    headSha: "head",
  };
  const api = fakeApi({
    pull: readyPull({
      number: 7,
      user: { login: "author" },
      requested_reviewers: [{ login: "alice" }],
    }),
    comments: [
      { id: 9, user: { login: "github-actions[bot]" }, body: stateCommentBody(state) },
    ],
    commits: [{ commit: { committer: { date: "2026-12-12T00:00:00Z" } } }],
    requestError: new Error("request failed"),
  });
  await assert.rejects(
    routePull({
      api,
      pullSummary: { number: 7 },
      repository: "AP-EYE/workspace",
      config,
      loads: new Map([["alice", 1]]),
      now: new Date("2026-12-14T00:00:00Z"),
    }),
    /request failed/,
  );
  assert.deepEqual(api.calls, [["request", "bob"]]);
});

test("next run reconciles a handoff whose comment update failed", async () => {
  const state = {
    version: 1,
    primary: "alice",
    backup: "bob",
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-12T00:00:00Z",
    slaHours: 24,
    handoffCount: 0,
    headSha: "head",
  };
  const api = fakeApi({
    pull: readyPull({
      number: 7,
      user: { login: "author" },
      requested_reviewers: [{ login: "bob" }],
    }),
    comments: [
      { id: 9, user: { login: "github-actions[bot]" }, body: stateCommentBody(state) },
    ],
    events: [
      {
        event: "review_requested",
        requested_reviewer: { login: "bob" },
        created_at: "2026-12-14T00:00:00Z",
      },
    ],
    commits: [{ commit: { committer: { date: "2026-12-12T00:00:00Z" } } }],
  });
  const result = await routePull({
    api,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map([["bob", 1]]),
    now: new Date("2026-12-14T01:00:00Z"),
  });
  assert.deepEqual(result, { action: "reconciled", reviewer: "bob" });
  assert.equal(api.calls.some(([action]) => action === "request"), false);
  assert.equal(api.calls.some(([action]) => action === "remove"), false);
  assert.match(api.calls[0][1], /한 번 인계했어요/);
});

test("draft or failed CI pauses the SLA and readiness restarts it", async () => {
  const state = {
    version: 1,
    primary: "alice",
    backup: "bob",
    assignedAt: "2026-12-12T00:00:00Z",
    lastCommitAt: "2026-12-12T00:00:00Z",
    slaHours: 24,
    handoffCount: 0,
    headSha: "head",
  };
  const pausedApi = fakeApi({
    pull: readyPull({
      number: 7,
      draft: true,
      user: { login: "author" },
      requested_reviewers: [{ login: "alice" }],
    }),
    comments: [
      { id: 9, user: { login: "github-actions[bot]" }, body: stateCommentBody(state) },
    ],
  });
  const paused = await routePull({
    api: pausedApi,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map([["alice", 1]]),
    now: new Date("2026-12-14T00:00:00Z"),
  });
  assert.deepEqual(paused, { action: "skipped", reason: "draft" });
  assert.match(pausedApi.calls[0][1], /대기 시간을 멈췄어요/);

  const resumedState = { ...state, pausedAt: "2026-12-14T00:00:00.000Z", pauseReason: "draft" };
  const resumedApi = fakeApi({
    pull: readyPull({
      number: 7,
      user: { login: "author" },
      requested_reviewers: [],
    }),
    comments: [
      {
        id: 9,
        user: { login: "github-actions[bot]" },
        body: stateCommentBody(resumedState),
      },
    ],
    commits: [{ commit: { committer: { date: "2026-12-12T00:00:00Z" } } }],
  });
  const resumed = await routePull({
    api: resumedApi,
    pullSummary: { number: 7 },
    repository: "AP-EYE/workspace",
    config,
    loads: new Map([["alice", 1]]),
    now: new Date("2026-12-15T00:00:00Z"),
  });
  assert.deepEqual(resumed, { action: "waiting", reviewer: "alice" });
  assert.deepEqual(resumedApi.calls[0], ["request", "alice"]);
  assert.match(resumedApi.calls[1][1], /2026-12-16T00:00:00.000Z/);
});
