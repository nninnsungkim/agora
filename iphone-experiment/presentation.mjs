// Presentation order is independent of conversation version and WAIT decisions.
export class PresentationCursor {
  constructor(sessionId) {
    this.sessionId = sessionId;
    this.revision = -1;
    this.card = null;
    this.cards = [];
    this.deadlines = new Map();
    this.confirmed = new Set();
  }

  pendingVerification(view) {
    const stack = view.guidance_stack ?? view.presentation?.guidance_stack;
    if (!view.verify_scheduled_display || !Array.isArray(stack)) return null;
    return stack.find(card => card.scheduled_talking_point && card.delivery_status === 'ISSUED' &&
      !this.confirmed.has(card.display_id) && !this.cards.some(row => row.display_id === card.display_id));
  }

  accept(view, { sentAt = 0, now = 0 } = {}) {
    if (view?.session_id !== this.sessionId || !Number.isInteger(view.presentation?.revision) ||
        view.presentation.revision < this.revision) return false;
    const stack = view.guidance_stack ?? view.presentation.guidance_stack;
    if (view.presentation.unchanged) {
      if (view.presentation.revision !== this.revision) return false;
      if (!Array.isArray(stack)) return true;
    }
    this.revision = view.presentation.revision;
    const cards = Array.isArray(stack) ? stack : [view.presentation.card].filter(Boolean);
    const deadlines = new Map();
    const visible = [];
    for (const card of cards) {
      const id = card.display_id;
      if (card.delivery_status === 'RENDER_CONFIRMED') this.confirmed.add(id);
      // Bound unacknowledged exposure by the original lease, including transit.
      const remaining = card.delivery_deadline_ms - view.server_now_ms;
      const deadline = card.delivery_status === 'ISSUED' && Number.isFinite(remaining)
        ? Math.min(this.deadlines.get(id) ?? Infinity, sentAt + remaining) : Infinity;
      deadlines.set(id, deadline);
      if (!this.confirmed.has(id) && card.delivery_status === 'ISSUED') {
        const waitingForScope = Array.isArray(stack) && card.scheduled_talking_point &&
          view.verified_display_id !== id && !this.cards.some(row => row.display_id === id);
        if (now > deadline || waitingForScope) {
          const previous = card.previous_wording;
          if (previous?.stack_id === card.stack_id && previous?.delivery_status === 'RENDER_CONFIRMED') {
            this.confirmed.add(previous.display_id);
            visible.push(previous);
          }
          continue;
        }
      }
      visible.push(card);
    }
    this.deadlines = deadlines;
    this.cards = visible;
    this.card = visible.at(-1) ?? null;
    return true;
  }

  canAcknowledge(displayId, now = 0) {
    return this.cards.some(card => card.display_id === displayId) &&
      (this.confirmed.has(displayId) || now <= this.deadlines.get(displayId));
  }

  confirm(displayId) {
    if (this.canAcknowledge(displayId)) this.confirmed.add(displayId);
  }
}

export function nextViewDelay(status) {
  return status?.pending || status?.research_pending ? 250 : 900;
}
