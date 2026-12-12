import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", (_event, ctx) => {
    if (ctx.model?.provider === "freehold-router") {
      ctx.model.headers = {
        ...ctx.model.headers,
        "X-Session-Id": ctx.sessionManager.getSessionId(),
      };
    }
  });

  pi.on("before_provider_headers", (event, ctx) => {
    if (ctx.model?.provider !== "freehold-router") {
      return;
    }
    for (const name of Object.keys(event.headers)) {
      if (name.toLowerCase() === "x-session-id") {
        delete event.headers[name];
      }
    }
    event.headers["X-Session-Id"] = ctx.sessionManager.getSessionId();
  });
}
