#!/usr/bin/env node
/*
 * Analyse Slippi replays with slippi-js and print one JSON object per game (JSON Lines).
 *
 *   node analyze.cjs game1.slp game2.slp ...
 *   printf '%s\n' a.slp b.slp | node analyze.cjs
 *
 * One Node start handles a whole set or upload, which matters because starting
 * Node and loading slippi-js costs more than analysing a short game.
 *
 * Ports are 1-4 everywhere in the output (slippi-js playerIndex + 1).
 * Frame numbers are slippi-js frame numbers: -123 is the first frame, -39 the
 * first playable one. A file that can't be read gives {path, ok: false, error}
 * and the run carries on; the exit code is 0 unless the arguments are wrong.
 *
 * Bump STATS_VERSION whenever the output changes, so `manage.py reanalyze_replays`
 * knows which stored games are stale.
 */
'use strict';

const fs = require('fs');
// The browser entry takes a byte buffer and doesn't pull in the network
// console code (enet, ws), which keeps the bundle small.
const { SlippiGame, moves } = require('@slippi/slippi-js');

const STATS_VERSION = 1;
const HIGHLIGHT_MIN_DAMAGE = 40;

const round = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? null : Math.round(x * 10 ** d) / 10 ** d);
const ratio = (r) => (r ? round(r.ratio, 3) : null);
const port = (idx) => (idx === null || idx === undefined || idx < 0 ? null : idx + 1);

function moveName(id) {
  try {
    return moves.getMoveShortName(id) || `move ${id}`;
  } catch (e) {
    return `move ${id}`;
  }
}

function conversionLabel(c) {
  const names = c.moves.map((m) => moveName(m.moveId));
  const shown = names.length > 6 ? names.slice(0, 3).concat(['…'], names.slice(-2)) : names;
  const dmg = Math.round((c.endPercent ?? c.currentPercent) - c.startPercent);
  return `${c.moves.length}-hit ${c.didKill ? 'kill ' : ''}conversion, ${dmg}%: ${shown.join(' > ')}`;
}

function analyzeFile(path) {
  const buf = fs.readFileSync(path);
  const game = new SlippiGame(new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength));
  const settings = game.getSettings();
  if (!settings || !settings.players) throw new Error('no game start block');
  const metadata = game.getMetadata() || {};
  const gameEnd = game.getGameEnd() || null;
  const stats = game.getStats();
  const latest = game.getLatestFrame();

  const players = settings.players.map((p) => ({
    port: port(p.playerIndex),
    character_id: p.characterId ?? null,
    costume: p.characterColor ?? null,
    nametag: p.nametag || '',
    display_name: p.displayName || '',
    connect_code: p.connectCode || '',
    type: p.type ?? null,
    start_stocks: p.startStocks ?? null,
  }));

  let winners = [];
  try {
    winners = game.getWinners() || [];
  } catch (e) {
    winners = [];
  }
  const winnerPort = winners.length === 1 ? port(winners[0].playerIndex) : null;

  const lastFrame = stats ? stats.lastFrame : (metadata.lastFrame ?? null);
  const out = {
    path,
    ok: true,
    stats_version: STATS_VERSION,
    settings: {
      stage_id: settings.stageId ?? null,
      slp_version: settings.slpVersion || '',
      is_teams: !!settings.isTeams,
      is_pal: !!settings.isPAL,
      players,
    },
    metadata: {
      start_at: metadata.startAt || null,
      last_frame: metadata.lastFrame ?? lastFrame,
      played_on: metadata.playedOn || null,
      console_nick: metadata.consoleNick || null,
    },
    game_end: {
      method: gameEnd ? gameEnd.gameEndMethod ?? null : null,
      lras_port: gameEnd ? port(gameEnd.lrasInitiatorIndex ?? null) : null,
      placements: gameEnd ? (gameEnd.placements || []).filter((pl) => settings.players.some((p) => p.playerIndex === pl.playerIndex)).map((pl) => ({ port: port(pl.playerIndex), position: pl.position ?? null })) : [],
      winner_port: winnerPort,
    },
    // Frames from the first playable frame (-39) to the last one. Seconds = / 60.
    duration_frames: stats ? stats.playableFrameCount : null,
    players: [],
    stats: null,
    highlights: [],
  };
  if (!stats) return out;

  const idxs = settings.players.map((p) => p.playerIndex);
  const opponentOf = (idx) => (idxs.length === 2 ? idxs.find((i) => i !== idx) : null);

  // Kills: each stock that ended. The killer is whoever landed the last killing
  // conversion on the victim, else (singles) the opponent.
  const killConv = stats.conversions.filter((c) => c.didKill);
  const kills = stats.stocks
    .filter((s) => s.endFrame !== null && s.endFrame !== undefined)
    .map((s) => {
      const conv = killConv.find((c) => c.playerIndex === s.playerIndex && c.endFrame === s.endFrame)
        || killConv.filter((c) => c.playerIndex === s.playerIndex && c.startFrame <= s.endFrame).pop();
      const killer = conv && conv.lastHitBy !== undefined && conv.lastHitBy !== null ? conv.lastHitBy : opponentOf(s.playerIndex);
      return { stock: s, conv, killer };
    });

  out.players = settings.players.map((p) => {
    const i = p.playerIndex;
    const ov = stats.overall.find((o) => o.playerIndex === i) || {};
    const ac = stats.actionCounts.find((a) => a.playerIndex === i) || {};
    const post = latest && latest.players[i] ? latest.players[i].post : null;
    const myKills = kills.filter((k) => k.killer === i);
    const pcts = myKills.map((k) => k.stock.endPercent ?? k.stock.currentPercent).filter((x) => x !== null && x !== undefined);
    return {
      port: port(i),
      won: winnerPort === null ? null : winnerPort === port(i),
      stocks_remaining: post ? post.stocksRemaining : null,
      end_percent: post ? round(post.percent, 1) : null,
      kills: ov.killCount ?? myKills.length,
      damage_dealt: round(ov.totalDamage, 1),
      openings_per_kill: ratio(ov.openingsPerKill),
      damage_per_opening: ratio(ov.damagePerOpening),
      neutral_wins: ov.neutralWinRatio ? ov.neutralWinRatio.count : null,
      neutral_win_ratio: ratio(ov.neutralWinRatio),
      counter_hits: ov.counterHitRatio ? ov.counterHitRatio.count : null,
      trades: ov.beneficialTradeRatio ? ov.beneficialTradeRatio.total : null,
      conversions: ov.conversionCount ?? null,
      successful_conversions: ov.successfulConversions ? ov.successfulConversions.count : null,
      l_cancel_success: ac.lCancelCount ? ac.lCancelCount.success : null,
      l_cancel_fail: ac.lCancelCount ? ac.lCancelCount.fail : null,
      inputs_per_minute: ratio(ov.inputsPerMinute),
      digital_inputs_per_minute: ratio(ov.digitalInputsPerMinute),
      digital_inputs: ov.inputCounts ? ov.inputCounts.buttons : null,
      avg_kill_percent: pcts.length ? round(pcts.reduce((a, b) => a + b, 0) / pcts.length, 1) : null,
    };
  });

  // Trimmed stats: no per-frame data, short keys where lists can be long.
  out.stats = {
    game_complete: stats.gameComplete,
    last_frame: stats.lastFrame,
    playable_frame_count: stats.playableFrameCount,
    overall: stats.overall.map((o) => ({
      port: port(o.playerIndex),
      input_counts: o.inputCounts,
      conversion_count: o.conversionCount,
      total_damage: round(o.totalDamage, 1),
      kill_count: o.killCount,
      successful_conversions: o.successfulConversions,
      inputs_per_minute: o.inputsPerMinute,
      digital_inputs_per_minute: o.digitalInputsPerMinute,
      openings_per_kill: o.openingsPerKill,
      damage_per_opening: o.damagePerOpening,
      neutral_win_ratio: o.neutralWinRatio,
      counter_hit_ratio: o.counterHitRatio,
      beneficial_trade_ratio: o.beneficialTradeRatio,
    })),
    action_counts: stats.actionCounts.map((a) => {
      const { playerIndex, ...rest } = a;
      return { port: port(playerIndex), ...rest };
    }),
    stocks: stats.stocks.map((s) => ({
      port: port(s.playerIndex),
      count: s.count,
      start_frame: s.startFrame,
      end_frame: s.endFrame ?? null,
      end_percent: round(s.endPercent ?? null, 1),
      death_animation: s.deathAnimation ?? null,
    })),
    // One row per conversion (punish): attacker port, victim port, frames,
    // percents, hit count, did it kill, opening type.
    conversions: stats.conversions.map((c) => ({
      port: port(c.lastHitBy),
      victim: port(c.playerIndex),
      start_frame: c.startFrame,
      end_frame: c.endFrame ?? null,
      start_percent: round(c.startPercent, 1),
      end_percent: round(c.endPercent ?? c.currentPercent, 1),
      hits: c.moves.length,
      kill: c.didKill,
      opening: c.openingType,
    })),
  };

  const hl = [];
  for (const k of kills) {
    const s = k.stock;
    const pct = round(s.endPercent ?? s.currentPercent, 1);
    hl.push({
      type: 'kill',
      port: port(k.killer),
      victim_port: port(s.playerIndex),
      start_frame: k.conv ? k.conv.startFrame : Math.max(-123, s.endFrame - 180),
      end_frame: s.endFrame,
      frame: s.endFrame,
      percent: pct,
      label: `Stock taken at ${Math.round(pct ?? 0)}%`,
      kill: true,
    });
  }
  for (const c of stats.conversions) {
    const dmg = (c.endPercent ?? c.currentPercent) - c.startPercent;
    if (dmg < HIGHLIGHT_MIN_DAMAGE && !c.didKill) continue;
    hl.push({
      type: 'conversion',
      port: port(c.lastHitBy),
      victim_port: port(c.playerIndex),
      start_frame: c.startFrame,
      end_frame: c.endFrame ?? stats.lastFrame,
      label: conversionLabel(c),
      damage: round(dmg, 1),
      kill: !!c.didKill,
      hits: c.moves.length,
      opening: c.openingType,
    });
  }
  hl.sort((a, b) => a.start_frame - b.start_frame || (a.type === 'kill') - (b.type === 'kill'));
  out.highlights = hl;
  return out;
}

function main() {
  let paths = process.argv.slice(2);
  if (paths.includes('--version')) {
    process.stdout.write(JSON.stringify({ stats_version: STATS_VERSION }) + '\n');
    return;
  }
  if (!paths.length) {
    paths = fs.readFileSync(0, 'utf8').split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  }
  for (const p of paths) {
    let line;
    try {
      line = JSON.stringify(analyzeFile(p));
    } catch (e) {
      line = JSON.stringify({ path: p, ok: false, stats_version: STATS_VERSION, error: String((e && e.message) || e).slice(0, 500) });
    }
    process.stdout.write(line + '\n');
  }
}

main();
