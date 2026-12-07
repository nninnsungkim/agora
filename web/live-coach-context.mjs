// A new view replaces the previous one, including an empty or withdrawn view.
// An issued refinement can still be awaiting browser admission. Use only the
// wording actually selected for this frame, including an approved fallback.
export function liveCoachContext(view, visibleCards = []) {
  const workspace = view?.workspace_context;
  if (!workspace) return { flow: [], knowledge: [], ...(view?.session_plan && {sessionPlan: view.session_plan}) };

  const sources = [
    ...(workspace.lookup_sources || []),
    ...[...visibleCards].reverse().flatMap(card => workspace.card_sources?.[card.display_id] || []),
    ...(workspace.plan_facts || []),
    workspace.session_source,
  ].filter(source => source?.url && /^https?:\/\//i.test(source.url));
  const facts = new Set(sources.filter(source => source.text).map(source => source.url));
  const knowledge = new Map();
  for (const source of sources) {
    if (!source.text && facts.has(source.url)) continue;
    const key = source.url + '\n' + (source.text || '');
    if (!knowledge.has(key)) knowledge.set(key, source);
  }
  const context = {flow: workspace.flow || [], knowledge: [...knowledge.values()]};
  if (workspace.session_plan) context.sessionPlan = workspace.session_plan;
  // An empty projection means the prepared paths have been covered or left.
  if (Array.isArray(workspace.inquiry_routes)) context.inquiryRoutes = workspace.inquiry_routes;
  if (workspace.plan_routes?.length) context.planRoutes = workspace.plan_routes;
  return context;
}
