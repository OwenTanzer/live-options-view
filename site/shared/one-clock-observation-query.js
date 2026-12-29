import {sessionAt,validSession} from './one-clock-session.js';

export const VERSION = 'one-clock.observations.v1';
export const ROUTE = '/api/one-clock/observations/v1';
const MINUTE = 60000;

export function parseScope(params) {
  const keys = ['session','instrument','from','through','limit','cursor'];
  for (const key of params.keys()) {
    if (!keys.includes(key) || params.getAll(key).length !== 1) return null;
  }
  const {session,instrument,from,through,limit='20',cursor} = Object.fromEntries(params);
  if (!validSession(session) || !/^[A-Z][A-Z0-9.-]{0,14}$/.test(instrument ?? '') ||
      !/^\d{13}$/.test(from) || !/^\d{13}$/.test(through) || +through < +from ||
      +through - +from > 10*MINUTE || +through > Date.now() ||
      sessionAt(+from)!==session || sessionAt(+through)!==session ||
      !/^(?:[1-9]|1\d|20)$/.test(limit) ||
      (cursor !== undefined && !/^[a-f0-9]{64}\.[1-9]\d{0,2}$/.test(cursor))) return null;
  return {session,instrument,from:+from,through:+through,limit:+limit,cursor};
}
