"""Read-only primitive import, deliberately excluding the old strategy/baseline loop."""
def verify_reference_floor():
    from research.lab.strategy_campaign_bt.state.structure import NoiseBuffer
    from research.lab.strategy_campaign_bt.management.structural_stop import structural_stop_long, structural_stop_short
    noise = NoiseBuffer(tick_resolution=.1, anchor_uncertainty=.2, volatility_component=.25)
    assert structural_stop_long(105., noise, 100.) == 104.75
    assert structural_stop_short(95., noise, 100.) == 95.25
    return {'legacy_noise_buffer_imported': True, 'legacy_structural_stop_contract': 'PASS',
            'legacy_signal_or_baseline_imported': False}
