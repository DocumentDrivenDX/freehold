import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", (_event, ctx) => {
    if (ctx.model?.provider === "freehold-router") {
      ctx.model.headers = {
        ...ctx.model.headers,
        "X-Session-Id": ctx.sessionManager.getSessionId(),
      };
    }
  });
}
