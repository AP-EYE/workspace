"""AP-EYE platform code.

inventory   spec + traffic -> API inventory
analyzers   analyzer connector (contract, built-in baseline analyzer)
guard       execution boundary, independent of any scanner tool
verdict     normal / hold / BOLA verdict made by AP-EYE
scanner     scanner adapter slot (Akto, ARTEX); empty for now
pipeline    five-stage run
dashboard   local dashboard server and web assets

The package is named ``ap_eye`` rather than ``platform`` because a top-level ``platform``
package shadows Python's standard ``platform`` module.
"""
