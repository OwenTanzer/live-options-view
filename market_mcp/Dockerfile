FROM node:22-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production
COPY --chown=node:node \
  market_mcp/auth.js \
  market_mcp/production.js \
  market_mcp/monitor_bundle.js \
  market_mcp/source.js \
  market_mcp/consumer.js \
  market_mcp/overview.js \
  market_mcp/overview_history.js \
  market_mcp/feed_health.js \
  market_mcp/order_flow.js \
  market_mcp/volume_pace.js \
  market_mcp/term_structure.js \
  market_mcp/hedge_cost.js \
  market_mcp/treasury_curve.js \
  market_mcp/theme_watchlist.js \
  market_mcp/guide.js \
  market_mcp/server.js \
  market_mcp/http.js \
  ./market_mcp/
COPY --chown=node:node market_data/overview/universe.json ./market_data/overview/
COPY --chown=node:node site/shared.js site/squeeze-calendar.json ./site/
COPY --chown=node:node site/shared/ ./site/shared/
# OCI labels are unavailable inside the container. Supply the same reviewed
# source SHA as the revision label. Local unversioned builds still work.
ARG SOURCE_SHA
RUN node -e "const sha=process.env.SOURCE_SHA; if(sha){require('node:assert/strict').match(sha,/^[0-9a-f]{40}$/);require('node:fs').writeFileSync('market_mcp/release-revision',sha)}"
USER node
STOPSIGNAL SIGTERM
CMD ["node", "--max-old-space-size=256", "market_mcp/production.js"]
