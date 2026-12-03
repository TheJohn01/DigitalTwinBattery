"""Download tab: the run's data."""
import json
import math

import streamlit as st

from dashboard.common import table


def render(*, cc_run, cd_run, cells_needed, chem, cool_run, cycles_df, download_tab, meta, n_run,
              na_fade_run, pack_kwh, retire_pct=None, series_df, soh_final, t_run, **_):
    """Download tab."""
    with download_tab:
        d1, d2, d3 = st.columns(3)
        d1.download_button("Capacity per cycle (CSV)", cycles_df.to_csv(index=False),
                           f"cycles_{chem}.csv", "text/csv", width="stretch")
        d2.download_button("Voltage & temperature (CSV)", series_df.to_csv(index=False),
                           f"time_series_{chem}.csv", "text/csv", width="stretch")
        # meta already holds chemistry, model, cycles_to_80pct, h_cooling and cycling_c
        metadata = dict(meta, charge_rate_C=cc_run, discharge_rate_C=cd_run, cycles=n_run,
                        ambient_c=t_run, cooling=cool_run, final_soh_pct=soh_final,
                        sodium_fade_per_cycle=na_fade_run, retire_below_pct=retire_pct,
                        pack_kwh=pack_kwh, cells_needed=cells_needed)
        # JSON has no infinity: "never" (e.g. cycles to 80 % beyond the horizon) is written as null
        finite = lambda v: (None if isinstance(v, float) and not math.isfinite(v)
                            else [finite(x) for x in v] if isinstance(v, (list, tuple)) else v)
        metadata = {k: finite(v) for k, v in metadata.items()}
        d3.download_button("Run settings (JSON)", json.dumps(metadata, indent=2, default=float),
                           f"settings_{chem}.json", "application/json", width="stretch")
        with st.expander("Preview: capacity per cycle"):
            table(cycles_df)
