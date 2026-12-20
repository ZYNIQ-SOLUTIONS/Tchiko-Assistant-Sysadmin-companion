import { defineAgent, type AgentConfigDefinition } from "@grok/agent-sdk";

const agent: AgentConfigDefinition = defineAgent({
  name: "tchiko-landing",
  description:
    "Updates the existing Tchiko landing page after each GitHub release and opens a review pull request.",
  model: {
    id: "grok-4.7",
    params: [
      { id: "reasoning_effort", value: "high" },
      { id: "fast", value: "true" },
    ],
  },
  tools: ["read", "edit", "grep", "glob"],
  local: {
    sandbox: true,
  },
});

export default agent;
