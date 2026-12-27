// Runs the third-party 2D field solver js-2d-fields (GPL-3.0-or-later,
// https://github.com/Ttl/js_2d_fields) on the cases scripts/crosscheck_2d.py
// hands it, and prints its results as JSON. The solver is NOT part of FYSA
// and is not shipped with it: this file only calls its public API.
//
//   node scripts/crosscheck_2d_js2d_runner.mjs <job.json>
//
// job.json: { "lib": "<path to the installed js-2d-fields package>",
//             "cases": [ { "name", "params", "freqs_hz" } ],
//             "settings": { ...createLine settings } }
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { join } from 'node:path';

const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const lib = await import(pathToFileURL(join(job.lib, 'index.js')).href);
const pkg = JSON.parse(readFileSync(join(job.lib, 'package.json'), 'utf8'));

function modeOut(m) {
    return {
        mode: m.mode ?? null, z0: m.Z0, eps_eff: m.eps_eff, c: m.C, c0: m.C0,
        r: m.RLGC.R, l: m.RLGC.L, g: m.RLGC.G, l_external: m.L_external,
        alpha_c_db_m: m.alpha_c, alpha_d_db_m: m.alpha_d,
        loss_via: m.lossVia ?? null,
    };
}

const out = { tool: 'js-2d-fields', version: pkg.version, settings: job.settings, cases: {} };
for (const c of job.cases) {
    const res = {};
    for (const backend of ['quasistatic', 'fullwave']) {
        const t0 = Date.now();
        const line = lib.createLine({ ...c.params, backend }, { ...job.settings, log: 'silent' });
        const freqs = [...c.freqs_hz].sort((a, b) => b - a);   // highest first: it sizes the mesh
        const per = {};
        let info = null;
        const warnings = new Set();
        for (const f of freqs) {
            const r = await line.solve(f);
            info ??= r.info;
            for (const w of r.warnings ?? []) warnings.add(`${w.reason}: ${w.message}`);
            per[String(f)] = {
                modes: r.modes.map(modeOut),
                matrix: r.RLGC_matrix ?? null,
            };
        }
        res[backend] = {
            freqs: per,
            mesh: info.mesh, passes: info.passes, converged: info.converged, stop: info.stop,
            certificate_error: info.certificate?.error ?? null,
            warnings: [...warnings], seconds: (Date.now() - t0) / 1000,
        };
    }
    out.cases[c.name] = res;
    process.stderr.write(`${c.name} done\n`);
}
process.stdout.write(JSON.stringify(out, null, 1));
