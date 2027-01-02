"""Run with:  python -m pytest tests/ -q

These are not decoration. They are the guard rail that stops a chemistry edit
silently breaking conservation. Keep them green.
"""
import sys
import copy
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gasifier import postprocess as pp
from gasifier import char
from gasifier import gas_phase
from gasifier import reactor_1d
from gasifier import reactor_2d
from gasifier.config import load_case
from gasifier import devolatilization as devol
from gasifier.species import (
    GAS_SPECIES,
    gas_density,
    h_species,
    mixture_mw,
    element_flows,
    h_gas_mixture,
)


def load_modified_case(tmp_path, update):
    with open(Path(__file__).resolve().parents[1] / "case" / "byu_case.yaml", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    modified = copy.deepcopy(raw)
    update(modified)
    case_path = tmp_path / "case.yaml"
    case_path.write_text(yaml.safe_dump(modified), encoding="utf-8")
    return load_case(case_path)


def test_case_rejects_nonpositive_geometry(tmp_path):
    with pytest.raises(ValueError, match="geometry diameter and length must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["geometry"].update(diameter_m=0))


def test_case_rejects_nonpositive_pressure(tmp_path):
    with pytest.raises(ValueError, match="operating pressure must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["operating"].update(pressure_Pa=-1))


def test_case_rejects_nonpositive_inlet_flow(tmp_path):
    with pytest.raises(ValueError, match="primary inlet mass flow must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["inlets"]["primary"].update(mass_flow_g_s=0))


@pytest.mark.parametrize(
    ("composition", "message"),
    [
        ({"O2": 0.9}, "must sum to one"),
        ({"O2": 1.1, "N2": -0.1}, "cannot be negative"),
        ({"unknown": 1.0}, "contains unknown species"),
    ],
)
def test_case_rejects_invalid_inlet_compositions(tmp_path, composition, message):
    def update(raw):
        raw["inlets"]["primary"]["composition_mol_frac"] = composition

    with pytest.raises(ValueError, match=message):
        load_modified_case(tmp_path, update)


def test_case_rejects_nonpositive_inlet_temperature(tmp_path):
    with pytest.raises(ValueError, match="secondary inlet temperature must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["inlets"]["secondary"].update(temperature_K=0))


def test_case_rejects_nonpositive_fuel_feed(tmp_path):
    with pytest.raises(ValueError, match="fuel feed rate must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["fuel"].update(feed_rate_kg_s=-0.1))


def test_case_rejects_unbalanced_proximate_analysis(tmp_path):
    with pytest.raises(ValueError, match="proximate analysis must sum to 100 wt%"):
        load_modified_case(
            tmp_path,
            lambda raw: raw["fuel"]["proximate_wt_pct"].update(ash=0),
        )


def test_case_rejects_unbalanced_ultimate_analysis(tmp_path):
    with pytest.raises(ValueError, match="ultimate analysis must sum to 100 wt%"):
        load_modified_case(
            tmp_path,
            lambda raw: raw["fuel"]["ultimate_wt_pct"].update(O=0),
        )


def test_case_rejects_nonphysical_particle_properties(tmp_path):
    with pytest.raises(ValueError, match="particle diameter and density must be positive"):
        load_modified_case(
            tmp_path,
            lambda raw: raw["fuel"]["particles"].update(density_kg_m3=0),
        )


def test_case_rejects_nonpositive_heating_value(tmp_path):
    with pytest.raises(ValueError, match="fuel HHV must be positive"):
        load_modified_case(tmp_path, lambda raw: raw["fuel"].update(hhv_MJ_per_kg=0))


def test_mixture_mw_rejects_unscaled_fractions():
    with pytest.raises(ValueError, match="mole fractions must sum to one"):
        mixture_mw({"O2": 0.5, "N2": 0.4})
    with pytest.raises(ValueError, match="unknown species"):
        mixture_mw({"Xe": 1.0})
    with pytest.raises(ValueError, match="nonempty and nonnegative"):
        mixture_mw({"O2": float("nan")})
    with pytest.raises(ValueError, match="unknown species"):
        element_flows({"Xe": 1.0})
    with pytest.raises(ValueError, match="nonnegative and finite"):
        element_flows({"O2": -1.0})


def test_gas_density_rejects_nonphysical_state():
    with pytest.raises(ValueError, match="pressure, temperature, and molecular weight must be positive and finite"):
        gas_density(101325, 0, 0.028)
    with pytest.raises(ValueError, match="pressure, temperature, and molecular weight must be positive and finite"):
        gas_density(float("inf"), 1000, 0.028)


def test_species_enthalpy_rejects_nonphysical_temperature():
    with pytest.raises(ValueError, match="species temperature must be positive and finite"):
        h_species("O2", -1)
    with pytest.raises(ValueError, match="species temperature must be positive and finite"):
        h_species("O2", float("inf"))


def test_devolatilization_rejects_nonphysical_temperature():
    with pytest.raises(ValueError, match="particle temperature must be positive and finite"):
        devol.devol_rate_constants(0)
    with pytest.raises(ValueError, match="particle temperature must be positive and finite"):
        devol.devol_rate_constants(float("nan"))


def test_devolatilization_rejects_negative_remaining_mass():
    with pytest.raises(ValueError, match="raw-coal mass must be nonnegative and finite"):
        devol.devol_mass_rate(-1e-6, 1200)


def test_volatile_partition_rejects_impossible_mass_splits():
    fractions = {"C": 0.7, "H": 0.1, "O": 0.15, "N": 0.05}
    with pytest.raises(ValueError, match="devolatilising mass must be nonnegative"):
        devol.partition(-1.0, 0.0, fractions)
    with pytest.raises(ValueError, match="char mass must lie between"):
        devol.partition(1.0, 1.1, fractions)
    with pytest.raises(ValueError, match="daf fractions"):
        devol.partition(1.0, 0.2, {"C": 0.7, "H": float("nan"), "O": 0.2, "N": 0.1})
    with pytest.raises(ValueError, match="volatile split assumptions"):
        devol.validate_split_assumptions({"oxygen_to_CO_fraction": 1.1, "h_fraction_to_CH4": 0.5})


def test_char_kinetics_reject_nonphysical_particle_states():
    with pytest.raises(ValueError, match="diameter must be positive and finite"):
        char.diffusion_coefficient(1200, 1000, 0)
    with pytest.raises(ValueError, match="particle temperature must be positive and finite"):
        char.kinetic_coefficient("C_O2", -1)
    with pytest.raises(ValueError, match="unknown char reaction"):
        char.kinetic_coefficient("C_Xe", 1100)
    with pytest.raises(ValueError, match="must be finite"):
        char.char_reaction_rate("C_O2", 1200, 1100, 1e-5, float("nan"), 1.0)


def test_validation_metrics_reject_malformed_series():
    with pytest.raises(ValueError, match="matching lengths"):
        pp.errors_against_experiment([0, 1], [0], [0], [0])
    with pytest.raises(ValueError, match="strictly increasing"):
        pp.errors_against_experiment([0, 0], [0, 1], [0], [0])
    with pytest.raises(ValueError, match="finite values"):
        pp.errors_against_experiment([0, 1], [0, float("nan")], [0], [0])


def test_exit_composition_rejects_nonphysical_amounts():
    c = load_case()
    result = {"moles": {sp: [0.0, -1.0 if sp == "CO" else 0.0] for sp in GAS_SPECIES}}
    with pytest.raises(ValueError, match="exit gas amounts"):
        pp.exit_composition(result)


def test_case_loads():
    c = load_case()
    assert c.area > 0
    assert c.coal_feed > 0
    assert abs(sum(c.raw["inlets"]["primary"]["composition_mol_frac"].values()) - 1.0) < 1e-6


def test_tier2_rejects_nonintegral_grid_dimensions():
    c = load_case()
    with pytest.raises(ValueError, match="grid dimensions must be integers"):
        reactor_2d.Grid2D(c, nr=2.5, nz=10)
    grid = reactor_2d.Grid2D(c, nr=2, nz=2)
    with pytest.raises(ValueError, match="finite values"):
        grid.integrate_radially([[1.0, float("nan")], [1.0, 2.0]])
    with pytest.raises(ValueError, match="first axis"):
        grid.integrate_radially(1.0)
    with pytest.raises(ValueError, match="radii and background must be finite"):
        reactor_2d._stream_weights(grid, float("nan"), None, 0.2)


def test_gas_reactions_reject_nonfinite_temperature():
    with pytest.raises(ValueError, match="reaction temperature must be positive and finite"):
        gas_phase.wgs_equilibrium_constant(float("nan"))
    with pytest.raises(ValueError, match="reaction temperature must be positive and finite"):
        gas_phase.reaction_rates({}, 0)
    assert gas_phase.wgs_equilibrium_constant(1.0) == gas_phase.wgs_equilibrium_constant(300.0)
    with pytest.raises(ValueError, match="concentrations must be nonnegative and finite"):
        gas_phase.reaction_rates({"CO": float("nan")}, 1200)
    with pytest.raises(ValueError, match="concentrations must be nonnegative and finite"):
        gas_phase.reaction_rates({"CO": -1.0}, 1200)
    with pytest.raises(ValueError, match="unknown reaction species"):
        gas_phase.reaction_rates({"Xe": 1.0}, 1200)
    with pytest.raises(ValueError, match="gas mixture flows must be nonnegative and finite"):
        h_gas_mixture({"CO": -1.0}, 1200)


def test_validation_metrics_reject_out_of_range_probes():
    with pytest.raises(ValueError, match="within model bounds"):
        pp.errors_against_experiment([0, 1], [0, 1], [-0.1], [0])
    with pytest.raises(ValueError, match="experimental coordinates must be strictly increasing"):
        pp.errors_against_experiment([0, 1], [0, 1], [0.8, 0.2], [0, 1])


def test_partition_conserves_elements():
    """The volatile split must conserve C, H, O exactly at any char yield."""
    c = load_case()
    y = devol.daf_fractions(c)
    M = {"C": 0.012011, "H": 0.001008, "O": 0.015999, "N": 0.014007}
    for char_frac in (0.0, 0.25, 0.5, 0.75):
        dm = 1.0
        p = devol.partition(dm, char_frac * dm, y)
        g = p["gases"]
        placed = {
            "C": g["CO"] + g["CO2"] + g["CH4"] + p["soot_C_kg"] / M["C"] + char_frac * dm / M["C"],
            "H": 4 * g["CH4"] + 2 * g["H2"] + 2 * g["H2O"],
            "O": g["CO"] + 2 * g["CO2"] + g["H2O"],
            "N": 2 * g["N2"],
        }
        for el in ("C", "H", "O", "N"):
            avail = dm * y[el] / M[el]
            assert abs(placed[el] - avail) / avail < 1e-9, (el, placed[el], avail)


def test_tier1_runs_and_conserves():
    c = load_case()
    r = reactor_1d.solve(c, n_out=60)
    eb = pp.element_balance(r)
    for el, d in eb.items():
        assert abs(d["error_pct"]) < 1.0, f"{el} balance off by {d['error_pct']:.3f}%"


def test_tier1_is_physically_sane():
    c = load_case()
    r = reactor_1d.solve(c, n_out=120)
    assert r["T"].max() > 1500.0, "no ignition - check numerics.ignition_T_K"
    assert r["x"]["O2"][-1] < 0.01, "O2 not consumed - check the feed ratio"
    assert r["x"]["CO"][-1] > 0.10, "no CO produced"
    assert 0.0 <= pp.carbon_conversion(r) <= 1.0
