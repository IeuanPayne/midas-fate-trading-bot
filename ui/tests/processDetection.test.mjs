import test from 'node:test';
import assert from 'node:assert/strict';
import { isBotProcessCommand } from '../lib/serverRuntime.js';

test('ignores shell wrapper commands that only mention the bot module', () => {
    assert.equal(isBotProcessCommand('bash -lc python -m trading_bot.bot --mode tv-webhook'), false);
    assert.equal(isBotProcessCommand('sh -c "python -m trading_bot.bot --mode mt5"'), false);
});

test('matches real python module invocations for the bot', () => {
    assert.equal(isBotProcessCommand('/Users/me/.venv/bin/python3 -m trading_bot.bot --mode tv-webhook'), true);
    assert.equal(isBotProcessCommand('python -m trading_bot.bot --mode mt5'), true);
    assert.equal(isBotProcessCommand('PYTHONPATH=/repo .venv/bin/python3 -m trading_bot.bot --mode mt5'), true);
    assert.equal(isBotProcessCommand('env PYTHONPATH=/repo python3 -m trading_bot.bot --mode tv-webhook'), true);
});
