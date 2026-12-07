// node --test prefs.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as P from './prefs.js';

// The preferences saved before the widget and ruler settings existed (the user's, 2026-12-07).
const SAVED = {
  agents: { claude: true, codex: true, gemini: true, agy3p: false },
  charts: { 'codex:week': true, 'codex:5h': false, 'gemini:5h': true, 'gemini:week': true, 'claude:5h': true, 'claude:week': true, 'agy3p:5h': false, 'agy3p:week': false },
};

test('saved preferences keep their agents and charts; the new settings start as before', () => {
  const p = P.normalizePrefs(SAVED);
  assert.deepEqual(p.agents, SAVED.agents);
  assert.deepEqual(p.charts, SAVED.charts);
  assert.deepEqual(p.widget, { claude: 'auto', codex: 'auto', gemini: 'auto', agy3p: 'auto' });
  assert.equal(p.rulers, 'all');
  assert.deepEqual(P.normalizePrefs(null), P.resetPrefs());
  // Unknown values take their default.
  const bad = P.normalizePrefs({ widget: { claude: 'sometimes', codex: 'both' }, rulers: 'some' });
  assert.equal(bad.widget.claude, 'auto');
  assert.equal(bad.widget.codex, 'both');
  assert.equal(bad.rulers, 'all');
});

test('every change keeps the settings it does not touch', () => {
  let p = P.setWidgetMode(SAVED, 'claude', '5h');
  p = P.setRulers(p, 'charts');
  p = P.toggleChart(p, 'codex:5h');
  p = P.toggleAgent(p, 'gemini');
  assert.equal(p.widget.claude, '5h');
  assert.equal(p.rulers, 'charts');
  assert.equal(p.charts['codex:5h'], true);
  assert.equal(p.agents.gemini, false);
  assert.equal(P.setRulers(p, 'nonsense').rulers, 'charts');
  assert.deepEqual(P.setWidgetMode(p, 'claude', 'nonsense'), P.normalizePrefs(p));
});

test('the widget\'s choices: an agent that is off is off in the widget; choosing a window turns it on', () => {
  const p = P.normalizePrefs(SAVED);
  assert.equal(P.widgetModes(p).agy3p, 'off');
  const on = P.setWidgetMode(p, 'agy3p', 'both');
  assert.equal(on.agents.agy3p, true);
  assert.equal(P.widgetModes(on).agy3p, 'both');
  // "off" hides it from the widget only.
  const hidden = P.setWidgetMode(p, 'claude', 'off');
  assert.equal(hidden.agents.claude, true);
  assert.equal(P.widgetModes(hidden).claude, 'off');
});

test('rulers: all, those whose chart is on, or none', () => {
  const p = P.normalizePrefs(SAVED);
  assert.ok(P.rulerEnabled(p, 'codex', false));
  assert.ok(!P.rulerEnabled(p, 'agy3p', true)); // the agent is off
  const byCharts = P.setRulers(p, 'charts');
  assert.ok(P.rulerEnabled(byCharts, 'codex', true));
  assert.ok(!P.rulerEnabled(byCharts, 'codex', false)); // codex:5h is off
  assert.ok(P.rulerEnabled(byCharts, 'claude', false));
  const none = P.setRulers(p, 'off');
  assert.ok(['claude', 'codex', 'gemini'].every((a) => !P.rulerEnabled(none, a, true)));
});
