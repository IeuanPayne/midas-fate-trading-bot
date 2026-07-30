import test from 'node:test';
import assert from 'node:assert/strict';
import { isBotProcessCommand, parsePsEtimeToSeconds } from '../lib/serverRuntime.js';

test('ignores shell wrapper commands that only mention the bot module', () => {
    assert.equal(isBotProcessCommand('bash -lc python -m trading_bot.bot --mode tv-webhook'), false);
    assert.equal(isBotProcessCommand('sh -c "python -m trading_bot.bot --mode mt5"'), false);
    assert.equal(isBotProcessCommand('powershell.exe -NoProfile -Command "python -m trading_bot.bot --mode mt5"'), false);
    assert.equal(isBotProcessCommand('cmd.exe /c "python -m trading_bot.bot --mode tv-webhook"'), false);
});

test('matches real python module invocations for the bot', () => {
    assert.equal(isBotProcessCommand('/Users/me/.venv/bin/python3 -m trading_bot.bot --mode tv-webhook'), true);
    assert.equal(isBotProcessCommand('python -m trading_bot.bot --mode mt5'), true);
    assert.equal(isBotProcessCommand('PYTHONPATH=/repo .venv/bin/python3 -m trading_bot.bot --mode mt5'), true);
    assert.equal(isBotProcessCommand('env PYTHONPATH=/repo python3 -m trading_bot.bot --mode tv-webhook'), true);
    assert.equal(isBotProcessCommand('"C:\\repo\\.venv\\Scripts\\python.exe" -m trading_bot.bot --mode tv-webhook'), true);
});

test('parses BSD etime values into seconds', () => {
    assert.equal(parsePsEtimeToSeconds('09:42'), 582);
    assert.equal(parsePsEtimeToSeconds('01:02:03'), 3723);
    assert.equal(parsePsEtimeToSeconds('2-03:04:05'), 183845);
    assert.equal(parsePsEtimeToSeconds('invalid'), 0);
});
