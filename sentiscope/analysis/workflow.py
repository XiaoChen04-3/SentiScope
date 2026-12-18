"""Shared single-target analysis after collection."""
from pathlib import Path
import tempfile
import json

from sentiscope.analysis.sentiment import annotate, connect
from sentiscope.messages import atomic_path, write
from sentiscope.messages import cn_range, safe_error
from sentiscope.providers.instruments import resolve
from sentiscope.reporting.report import render


def fork_run(source):
    """Create a fresh sibling for a replay and retain the source unchanged."""
    source = Path(source).resolve()
    if not (source/'messages.jsonl').is_file():
        raise ValueError('恢复目录缺少消息')
    out = Path(tempfile.mkdtemp(prefix='replay-', dir=source.parent))
    write(out/'source-run.jsonl', [dict(source=str(source))])
    checkpoint = source/'report.json'
    if checkpoint.exists():
        data = json.loads(checkpoint.read_text('utf8'))
        threads = {k: {field: v.get(field) for field in ('filtered', 'mismatch', 'done')}
                   for k, v in data.get('threads', {}).items()}
        with atomic_path(out/'report.json') as temp:
            temp.write_text(json.dumps(dict(symbol=data.get('symbol'), threads=threads), ensure_ascii=False), 'utf8')
    return out


def _analyze_target_impl(code, rows, out, db_path, market, *, provider=None, key=None,
                   infer=True, online_name=True, resume=False, prices=None,
                   review=None, notify=lambda message: None, label_source=None,
                   study_mode='off', study_cutoff=None, study_config=None,
                   offline=False, enable_news=True, news_token=None, analysis_run_id=None,
                   analysis_config=None, database=None):
    """Run the common stages with entry-point-specific market and review policies."""
    out, db_path, market = Path(out), Path(db_path), Path(market)
    if not rows or any(r['symbol'] != code for r in rows):
        raise ValueError('没有匹配的发言')
    name = resolve(code, rows, online=online_name)
    # Preserve the exact model input used by the source run during recovery.
    rows = [dict(r) if label_source is not None else dict(r, symbol_name=name) for r in rows]
    out.mkdir(parents=True, exist_ok=True)
    if not resume:
        write(out/'messages.jsonl', rows)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if str(db_path) != ':memory:':
        from sentiscope.storage import upsert_canonical_messages
        upsert_canonical_messages(db_path, rows)
    notify(f'正在标注 {name} · {len(rows)} 条发言')
    db = connect(db_path)
    try:
        # Offline replay uses the model recorded with each validated label.
        # Keep configured provider identity for research-cache lookup only.
        label_provider=None if offline else provider
        data = annotate(rows, db, out, infer=infer, provider=label_provider,
                        key=key, label_source=label_source)
    finally:
        db.close()
    market_data=None
    market_error=None
    if prices:
        try:
            market_data=prices(code, rows, out, market)
        except Exception as exc:
            market_error=safe_error(exc,(key,))
            notify('行情暂不可用，继续生成报告')
    if study_mode not in ('off',None):
        # A legacy market callback may have written a cache and returned None.
        # Read that cache without another network request and use the same object
        # for event construction and the report.
        if not isinstance(market_data,dict):
            try:
                from sentiscope.providers.market import load_market
                market_data=load_market(code,*cn_range(rows),cache=market,token=None,
                    offline=True,cutoff=study_cutoff,config=study_config)
            except Exception as exc:
                market_error=market_error or safe_error(exc,(key,))
                market_data=None
        if not isinstance(market_data,dict):
            market_data=dict(symbol=code,bars=[],history=[],calendar=[],benchmarks={},
                             optional={},sources={},status='not_ready',
                             source_status='not_available',coverage={},
                             issues=['market_unavailable'])
        study_view=None
        report_market=market_data
        report_rows=data
        if study_cutoff is not None:
            try:
                from sentiscope.analysis.study import _asof_rows, _available_market
                report_rows,_=_asof_rows(data,study_cutoff)
                report_market=_available_market(market_data,study_cutoff)
            except (TypeError,ValueError,KeyError):
                # An invalid cutoff or timestamp must fail closed for the report.
                report_rows=[]
                report_market=dict(symbol=code,ts_code=market_data.get('ts_code'),
                    bars=[],history=[],calendar=[],benchmarks={},optional={},sources={},
                    status='not_ready',source_status='not_available',coverage={},
                    issues=['asof_filter_failed'])
        try:
            from sentiscope.analysis.study import build_study
            result=build_study(data,market_data,out=out,config=study_config,
                mode='asof' if study_cutoff is not None else 'review',cutoff=study_cutoff,
                rule_events=False)
            report_market=result.get('market',market_data)
            report_rows=result.get('rows',report_rows)
            study_view=dict(manifest=result['manifest'],windows=result['windows'],
                events=result['events'],evidence=result['evidence'],local=result['local'],status='ready',
                agent_status='facts_only')
            if result['manifest'].get('market_status')!='ok':
                study_view['pricing_note']='整体行情覆盖存在缺口；事件资格按各交易日数据判定'
            if study_mode in ('single','auto','independent'):
                try:
                    from sentiscope.analysis.daily_agents import run_daily_judgments
                    from sentiscope.analysis.period import summarize_period
                    from sentiscope.analysis.pricing import publish
                    from sentiscope.providers.news import NewsSearch
                    daily = run_daily_judgments(
                        result, report_rows, provider=provider, key=key, offline=offline,
                        agent_mode=study_mode, name=name, enable_news=enable_news,
                        news_search=NewsSearch(news_token) if enable_news else None,
                        db_path=None if str(db_path)==':memory:' else db_path, notify=notify)
                    notify('分析全期收盘价、情绪、预期与交易趋势')
                    period = summarize_period(result, daily['days'], provider=provider, key=key,
                                              offline=offline, db_path=db_path)
                    daily['period'] = period
                    daily['http_calls'] += period['http_calls']
                    study_view.update(period=period, daily_judgments=daily['days'], daily_agent_status=daily['status'],
                                      agent_status=daily['status'], http_calls=daily['http_calls'])
                    study_view['events'] = publish(result, daily)
                except Exception as exc:
                    study_view.update(agent_status='facts_only_model_error',
                                      daily_agent_status='facts_only_model_error',
                                      agent_error=safe_error(exc, (key, news_token)))
            if market_error:
                study_view['market_warning']=market_error
        except Exception as exc:
            reason=safe_error(exc,(key,))
            study_view=dict(status='error',
                error_title='研究数据校验失败' if isinstance(exc,ValueError) else '研究暂不可用',
                error=reason,market_warning=market_error)
            if study_cutoff is not None:
                study_view['manifest']=dict(symbol=code,mode='asof',decision_at=study_cutoff)
        report=render(report_rows,out,market,market_data=report_market,study=study_view,
                      analysis_run_id=analysis_run_id,config=analysis_config,database=database)
    else:
        if prices and market_data is None:
            # The legacy callback can have populated the flat cache already.
            pass
        report = render(data, out, market, analysis_run_id=analysis_run_id,
                        config=analysis_config,database=database)
    if review and study_mode in ('off',None):
        review(out)
    return report


def analyze_target(code, rows, out, db_path, market, *, provider=None, key=None,
                   infer=True, online_name=True, resume=False, prices=None,
                   review=None, notify=lambda message: None, label_source=None,
                   study_mode='off', study_cutoff=None, study_config=None,
                   offline=False, enable_news=True, news_token=None):
    """Reserve the run generation before analysis and record failures as terminal runs."""
    from sentiscope.storage import begin_analysis_run, finish_analysis_run

    if not rows or any(row.get('symbol') != code for row in rows):
        return _analyze_target_impl(
            code, rows, out, db_path, market, provider=provider, key=key,
            infer=infer, online_name=online_name, resume=resume, prices=prices,
            review=review, notify=notify, label_source=label_source,
            study_mode=study_mode, study_cutoff=study_cutoff,
            study_config=study_config, offline=offline, enable_news=enable_news,
            news_token=news_token,
        )

    config = study_config.as_dict() if hasattr(study_config, 'as_dict') else dict(study_config or {})
    config.update(
        analysis_mode=study_mode or 'off',
        label_model=getattr(provider, 'model', None),
        offline=bool(offline), enable_news=enable_news,
    )
    if str(db_path) == ':memory:':
        return _analyze_target_impl(
            code, rows, out, db_path, market, provider=provider, key=key,
            infer=infer, online_name=online_name, resume=resume, prices=prices,
            review=review, notify=notify, label_source=label_source,
            study_mode=study_mode, study_cutoff=study_cutoff,
            study_config=study_config, offline=offline, enable_news=enable_news,
            news_token=news_token,
            analysis_config=config,
        )

    try:
        start, end = cn_range(rows)
    except (KeyError, TypeError, ValueError):
        start = end = None
    run_id = begin_analysis_run(
        db_path, code, config=config, start_date=start, end_date=end,
        output_dir=out,
    )
    try:
        return _analyze_target_impl(
            code, rows, out, db_path, market, provider=provider, key=key,
            infer=infer, online_name=online_name, resume=resume, prices=prices,
            review=review, notify=notify, label_source=label_source,
            study_mode=study_mode, study_cutoff=study_cutoff,
            study_config=study_config, offline=offline, enable_news=enable_news,
            news_token=news_token,
            analysis_run_id=run_id, analysis_config=config, database=db_path,
        )
    except KeyboardInterrupt:
        finish_analysis_run(db_path, run_id, 'cancelled')
        raise
    except Exception:
        finish_analysis_run(db_path, run_id, 'failed')
        raise
