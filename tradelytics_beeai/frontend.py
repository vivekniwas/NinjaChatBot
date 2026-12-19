"""Streamlit UI: direct coordinator invocation and per-query live diagnostics."""
import asyncio
import json
import logging
import os
import uuid
import streamlit as st
from agents import BeeAICoordinator
from diagnostics import progress_scope
from schemas import UserInquiry, UserInquiryResponse

logging.basicConfig(level=logging.INFO)

HELP_CENTER_URL = 'https://www.tradelyticsninja.com/Support'
PREFERRED_SAMPLE_SECTORS = (
    'Information Technology',
    'Health Care',
    'Financials',
    'Energy',
    'Consumer Staples',
    'Industrials',
)


def submit(inquiry: UserInquiry, on_progress=None) -> UserInquiryResponse:
    async def run():
        with progress_scope(on_progress):
            return await BeeAICoordinator().run(inquiry)
    parsed = asyncio.run(run())
    if parsed.InquiryId != inquiry.InquiryId or parsed.SessionId != inquiry.SessionId:
        raise RuntimeError('Response correlation mismatch')
    return parsed


@st.cache_data(ttl=1800, show_spinner=False)
def load_guide_catalog(demo: bool):
    """Load the same sector, ranking, and portfolio catalogs the search uses."""
    from tools import GetAvailableSectors, GetPortfolioTypes, GetRankingDefinitions
    return {
        'sectors': json.loads(GetAvailableSectors()),
        'rankings': json.loads(GetRankingDefinitions()),
        'portfolios': json.loads(GetPortfolioTypes()),
        'demo': demo,
    }


def ranking_outlooks(rankings):
    labels = []
    for ranking in rankings:
        for outlook in ranking.get('SupportedOutlooks') or []:
            if outlook not in labels:
                labels.append(outlook)
    return labels


def ranking_types(rankings):
    names = []
    for ranking in rankings:
        name = ranking.get('Ranking')
        if name and name not in names:
            names.append(name)
    return names


def star_scale(rankings):
    for ranking in rankings:
        if ranking.get('ColumnName', '').endswith('Rank') and ranking.get('MinimumRank') is not None:
            return ranking.get('MinimumRank'), ranking.get('MaximumRank')
    return None, None


def sample_sectors(sectors):
    names = [s['SectorName'] for s in sectors if s.get('SectorName')]
    chosen = [name for name in PREFERRED_SAMPLE_SECTORS if name in names]
    for name in names:
        if name not in chosen:
            chosen.append(name)
        if len(chosen) >= 5:
            break
    return chosen or names


def sample_questions(catalog):
    sectors = sample_sectors(catalog['sectors'])
    first = sectors[0] if sectors else 'Information Technology'
    second = sectors[1] if len(sectors) > 1 else first
    third = sectors[2] if len(sectors) > 2 else first
    fourth = sectors[3] if len(sectors) > 3 else second
    fifth = sectors[4] if len(sectors) > 4 else first
    if catalog['demo']:
        return [
            f'Find {first} instruments with Exceptional Fundamental outlook and ROE greater than 20%.',
            f'Find {second} instruments with Very Good Fundamental outlook and ROE above 15%.',
            f'Find {first} instruments with a Fundamental rank of 8 or higher.',
            f'Find {second} instruments with Good Fundamental outlook.',
            f'Find {first} instruments with Poor Fundamental outlook and ROE below 10%.',
            f'For a Quality portfolio, find {first} instruments with Exceptional Fundamental outlook.',
            f'Find the top 5 {first} instruments by ROE with Exceptional Fundamental outlook.',
            f'Find {second} instruments with a Fundamental rank of 7 or higher and ROE greater than 20%.',
            f'Find {first} instruments with Exceptional Fundamental outlook and Net Margin greater than 15%.',
            f'Find {second} instruments with Good Fundamental outlook and Debt to Equity less than 1.',
        ]
    return [
        f'Find {first} stocks with Exceptional Fundamental outlook and Revenue YoY Growth above 20%.',
        f'For a Growth portfolio type, find {second} instruments with Exceptional Fundamental outlook and Free Cash Flow greater than 0.',
        f'Find {third} stocks with Good Fundamental outlook for a Quality portfolio and Book Value YoY Growth above 10%.',
        f'Find the top 10 {first} stocks by Free Cash Flow with Exceptional Fundamental outlook.',
        f'Find {first} stocks with Poor Fundamental outlook and Total Debt YoY Growth above 20%.',
        f'Find {second} stocks with Very Good Fundamental outlook and Net Income greater than 0.',
        f'Find {fourth} stocks with a Fundamental star rating of 4 or higher.',
        f'Find {fifth} stocks with Exceptional Fundamental outlook and Revenue greater than 1000000000.',
        f'Find {second} stocks with Exceptional Fundamental outlook and Net Margin greater than 15%.',
        f'Find {third} stocks with Good Fundamental outlook and Debt to Equity less than 1.',
    ]


def render_how_to():
    st.subheader('How to search')
    st.markdown(
        'Ask for instruments in plain language. Every inquiry needs at least one '
        '**Fundamental ranking** criterion. You can add a sector, one or more metrics with thresholds, '
        'a portfolio type, and a top-N order such as top 10 by Free Cash Flow. '
        'Each inquiry is read on its own, so include every filter you want applied.'
    )

    demo = os.getenv('TRADELYTICS_DEMO') == '1'
    catalog = None
    try:
        catalog = load_guide_catalog(demo)
    except Exception:
        logging.exception('Search guide catalog failed')

    st.markdown('#### Ranking types')
    if catalog:
        types = ranking_types(catalog['rankings'])
        outlooks = ranking_outlooks(catalog['rankings'])
        low, high = star_scale(catalog['rankings'])
        if types:
            st.markdown('Searchable ranking: **' + '**, **'.join(types) + '**.')
        if outlooks:
            st.markdown(
                'Use one of these outlook labels: **' + '**, **'.join(outlooks) + '**. '
                'Exceptional is the highest outlook and Poor is the lowest.'
            )
        if low is not None and high is not None:
            st.markdown(
                f'You can also search by star rating from **{low:g}** to **{high:g}**. Higher is better. '
                'For example, ask for a Fundamental star rating of 4 or higher.'
            )
        st.markdown('The Fundamental rating used by the search depends on the portfolio type named in the inquiry.')
    else:
        st.markdown(
            'Search uses the Fundamental ranking. Outlook labels are **Exceptional**, **Very Good**, '
            '**Good**, and **Poor**. You can also ask for a star rating, for example 4 or higher. '
            'The Fundamental rating depends on the portfolio type named in the inquiry.'
        )

    st.markdown('#### Portfolio types')
    st.markdown('These portfolio types can be searched. Each one selects a different Fundamental rating:')
    if catalog and catalog['portfolios']:
        for portfolio in catalog['portfolios']:
            name = portfolio.get('PortfolioType')
            if not name:
                continue
            line = f"- **{name}**"
            description = (portfolio.get('Description') or '').strip()
            if description:
                line += f': {description}'
            elif portfolio.get('IsDefault'):
                line += ': used when no portfolio type is given.'
            st.markdown(line)
    else:
        st.markdown('- **Balanced**: Balanced fundamental rating. Used when no portfolio type is given.')
        st.markdown('- **Growth**: Fundamental rating for a growth portfolio.')
        st.markdown('- **Value**: Fundamental rating for a value portfolio.')
        st.markdown('- **Quality**: Fundamental rating for a quality portfolio.')

    st.markdown('#### Sectors')
    if catalog and catalog['sectors']:
        st.markdown('These sectors can be searched:')
        for sector in catalog['sectors']:
            aliases = [a for a in sector.get('Aliases') or [] if a]
            line = f"- **{sector['SectorName']}**"
            if aliases:
                line += ' (' + ', '.join(aliases) + ')'
            st.markdown(line)
    else:
        st.markdown(
            'Use the sector name as it appears in Tradelytics, such as Information Technology, '
            'Health Care, Financials, or Energy. The live sector list could not be loaded for this page.'
        )

    st.markdown('#### Metrics')
    st.markdown(
        'For the list of metrics under Fundamental Assessment that can be searched, open the '
        f'[Tradelytics Help Center]({HELP_CENTER_URL}). '
        'Include the metric name and a threshold, for example Revenue YoY Growth above 20% '
        'or Free Cash Flow greater than 0. Growth thresholds can be written as a percent. '
        'To rank the matches, ask for the top N by a metric, for example top 10 by Free Cash Flow. '
        'If a requested metric is not available yet, the search identifies the XBRL tags and calculation logic, '
        'saves that definition, and shows that the metric will be calculated soon.'
    )

    st.markdown('#### Sample questions')
    questions = sample_questions(catalog) if catalog else [
        'Find Information Technology stocks with Exceptional Fundamental outlook and Revenue YoY Growth above 20%.',
        'For a Growth portfolio type, find Health Care instruments with Exceptional Fundamental outlook and Free Cash Flow greater than 0.',
        'Find Health Care stocks with Exceptional Fundamental outlook and Net Margin greater than 15%.',
        'Find Financials stocks with Good Fundamental outlook and Debt to Equity less than 1.',
    ]
    for question in questions:
        st.markdown(f'- {question}')


st.set_page_config(page_title='Tradelytics Search Bot', layout='wide')
st.title('Tradelytics Search Bot')
st.caption('Inference provider: '+os.getenv('LLM_PROVIDER','embedded')+' | Native Python tools')
if 'session_id' not in st.session_state:
    st.session_state.session_id=str(uuid.uuid4())
    st.session_state.previous_id=None
    st.session_state.response=None
    st.session_state.events=[]

left, right = st.columns([1.15, 1], gap='large')
with right:
    render_how_to()
with left:
    example=('Find semiconductor instruments with Exceptional Fundamental outlook and ROE greater than 20%.' if os.getenv('TRADELYTICS_DEMO')=='1'
             else 'Find Information Technology stocks with Exceptional Fundamental outlook and revenue growth above 20%.')
    with st.form('inquiry_form'):
        text=st.text_area('Instrument inquiry',height=180,placeholder=example)
        show_results=st.checkbox('Show tool results in diagnostic trace (may contain sensitive data)',value=False)
        submitted=st.form_submit_button('Submit inquiry')
    if submitted:
        st.session_state.response=None
        st.session_state.events=[]
        if not text.strip():
            st.warning('Please enter an inquiry.')
        else:
            try:
                inquiry=UserInquiry(SessionId=st.session_state.session_id,PreviousInquiryId=st.session_state.previous_id,InquiryText=text)
                with st.status('Processing inquiry...',expanded=True) as status:
                    live=st.empty()
                    def progress(event):
                        if not show_results:
                            event={k:v for k,v in event.items() if k!='result'}
                        st.session_state.events.append(event)
                        status.update(label=f"{event['elapsed']}s — {event['message']}")
                        live.code('\n'.join(f"{e['elapsed']:>6}s  {e['message']}" + (f" ({e['chunks']} chunks)" if 'chunks' in e else '') for e in st.session_state.events[-20:]),language=None)
                    st.session_state.response=submit(inquiry,progress)
                    st.session_state.previous_id=inquiry.InquiryId
                    failed=st.session_state.response.Status.value == 'SystemError'
                    # Also catch the explicit error event regardless of enum spelling.
                    failed=failed or any('Coordinator failed' in e['message'] for e in st.session_state.events)
                    status.update(label='Inquiry failed' if failed else 'Inquiry finished',state='error' if failed else 'complete')
            except Exception as exc:
                logging.exception('Inquiry failed')
                st.error(f'Unable to complete inquiry: {type(exc).__name__}: {exc}')
    response=st.session_state.response
    if response is not None:
        st.subheader('Response Message')
        st.text(response.ResponseMessage)
        for instrument in response.Instruments:
            label=f'{instrument.Instrument} — {instrument.InstrumentName or ""}'
            if instrument.Instrument.startswith('DEMO') and response.ResponseMessage.startswith('DEMO'):
                st.text(label+' (synthetic; no research page)')
            else:
                st.link_button(label,url=instrument.ResearchURL)
    if st.session_state.events:
        with st.expander('Execution diagnostics'):
            st.json(st.session_state.events)
