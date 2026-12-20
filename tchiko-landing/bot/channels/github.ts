import type { ChannelDefinition } from "@grok/agent-sdk/channels";
import { githubChannel, type GitHubChannelState } from "@grok/agent-sdk/channels/github";
import { isDraftReleasePayload, tagFromReleasePayload } from "../lib/release.js";
import { RELEASE_WORKFLOW_NAME, REPO_FULL_NAME, isWatchedRepo } from "../lib/repo.js";
import { wakeForRelease } from "../lib/wake.js";

const channel: ChannelDefinition<GitHubChannelState> = githubChannel({
  botName: "tchiko-landing",
  cursorAccount: {
    repos: [REPO_FULL_NAME],
    permissions: "contents-write",
  },
  webhookEvents: ["release", "workflow_run"],
  continuation: "github.none/v2",
  deliverReplies: false,
  onPullRequest: () => null,
  onComment: () => null,
  onEvent: (ctx, event) => {
    if (!isWatchedRepo(ctx.repository.fullName)) {
      return null;
    }
    if (event.eventName !== "release") {
      return null;
    }
    if (event.action !== "published" && event.action !== "released") {
      return null;
    }
    if (isDraftReleasePayload(event.payload)) {
      return null;
    }
    const tag = tagFromReleasePayload(event.payload);
    return {
      task: async ({ send }) => {
        await wakeForRelease({ ctx, send, tag });
      },
    };
  },
  onWorkflowRun: (ctx, run) => {
    if (!isWatchedRepo(ctx.repository.fullName)) {
      return null;
    }
    if (run.action !== "completed" || run.conclusion !== "success") {
      return null;
    }
    if (run.name !== RELEASE_WORKFLOW_NAME) {
      return null;
    }
    return {
      task: async ({ send }) => {
        await wakeForRelease({ ctx, send });
      },
    };
  },
});

export default channel;
