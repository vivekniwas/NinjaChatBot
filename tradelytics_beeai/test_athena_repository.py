"""Unit tests for AthenaRepository.sectors()/rankings() with a fake run_query (no AWS calls)."""
import pytest

import tools
from schemas import RankingOutlook, RankingType

STANDARD = ['Communication Services', 'Consumer Discretionary', 'Consumer Staples', 'Energy', 'Financials',
            'Health Care', 'Industrials', 'Information Technology', 'Materials', 'Real Estate', 'Utilities']


def fake_query(sector_rows=None, scale=None, labels=None):
    calls = []

    def run(sql, params=()):
        calls.append((sql, list(params)))
        if 'DISTINCT sector' in sql:
            return [{'sector': s} for s in sector_rows]
        if 'MIN(' in sql:
            return [scale]
        if 'AS label' in sql:
            return [{'label': l} for l in labels]
        raise AssertionError(f'unexpected SQL: {sql}')
    run.calls = calls
    return run


def full_scale(low=1, high=5):
    cols = {c for per_type in tools.RANKING_STAR_COLUMNS.values() for c in per_type.values()}
    return {**{f'min_{c}': low for c in cols}, **{f'max_{c}': high for c in cols}}


def test_sectors_normalized_excluded_and_aliased(monkeypatch):
    run = fake_query(sector_rows=STANDARD + ['Market', 'Technology', 'Telecommunications', 'Education',
                                              'Educational Services', ' ', None])
    monkeypatch.setattr(tools, 'run_query', run)
    result = tools.AthenaRepository().sectors()
    assert [s.SectorName for s in result] == sorted(STANDARD)
    by_name = {s.SectorName: s for s in result}
    assert by_name['Information Technology'].SectorId == 'INFORMATION_TECHNOLOGY'
    assert by_name['Information Technology'].Aliases == ['Technology', 'Tech', 'IT']
    assert by_name['Communication Services'].Aliases == ['Communications', 'Telecom', 'Telecommunications']
    assert by_name['Consumer Discretionary'].Aliases == ['Consumer Cyclical', 'Education', 'Educational Services']
    assert run.calls[0][1] == ['Stock']
    assert '?' in run.calls[0][0]


def test_sectors_fail_if_normalization_target_missing(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_query(sector_rows=['Health Care', 'Technology']))
    with pytest.raises(ValueError, match='normalization targets'):
        tools.AthenaRepository().sectors()


def test_rankings_three_types(monkeypatch):
    scale = full_scale()
    scale['min_newsstars'] = 2          # Qualitative uses only newsstars
    run = fake_query(scale=scale, labels=['Good', 'Poor', 'Exceptional', 'Very Good'])
    monkeypatch.setattr(tools, 'run_query', run)
    result = tools.AthenaRepository().rankings()
    assert [r.ColumnName for r in result] == ['FundamentalRank', 'FundamentalOutlook', 'TechnicalRank',
                                              'TechnicalOutlook', 'QualitativeRank', 'QualitativeOutlook']
    by = {r.ColumnName: r for r in result}
    assert (by['QualitativeRank'].MinimumRank, by['QualitativeRank'].MaximumRank) == (2.0, 5.0)
    assert (by['TechnicalRank'].MinimumRank, by['TechnicalRank'].MaximumRank) == (1.0, 5.0)
    assert 'Same for every portfolio type' in by['QualitativeRank'].Description
    assert 'Depends on the portfolio type' in by['TechnicalRank'].Description
    assert by['TechnicalOutlook'].SupportedOutlooks == [RankingOutlook.EXCEPTIONAL, RankingOutlook.VERY_GOOD,
                                                        RankingOutlook.GOOD, RankingOutlook.POOR]
    for column in ('newsstars', 'techgrowthstars', 'fundqualitystars'):
        assert f'MIN({column})' in run.calls[0][0]
    assert 'technicalrank' in run.calls[1][0] and 'qualitativerank' in run.calls[1][0]


def test_rankings_reject_unknown_label(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_query(scale=full_scale(), labels=['Good', 'Bad']))
    with pytest.raises(ValueError, match="Unexpected ranking labels"):
        tools.AthenaRepository().rankings()


def test_rankings_fail_on_empty_table(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_query(scale=full_scale(None, None), labels=['Good']))
    with pytest.raises(ValueError, match='No Fundamental star ratings'):
        tools.AthenaRepository().rankings()


def test_tool_functions_encode_json(monkeypatch):
    monkeypatch.setattr(tools, 'run_query', fake_query(sector_rows=STANDARD, scale=full_scale(), labels=['Good']))
    assert '"SectorName": "Energy"' in tools.GetAvailableSectors()
    out = tools.GetRankingDefinitions()
    assert '"ColumnName": "FundamentalRank"' in out and '"ColumnName": "QualitativeOutlook"' in out
