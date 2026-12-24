import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, ArrowUpRight, BookOpen, ChevronRight, Clock3, Search, X } from 'lucide-react';
import PageLayout from '../components/ui/PageLayout';
import { findWikiArticles, wikiArticles, wikiCategories } from '../data/wiki';

export default function HelpPage() {
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [selectedCategory, selectCategory] = useState<string>('all');
  const category = wikiArticles.find(item => item.id === params.get('article'))?.category || selectedCategory;
  function setCategory(value: string) { selectCategory(value); setParams({}, { replace: true }); }
  const visible = findWikiArticles(query, category);
  const requested = params.get('article');
  const previousArticle = useRef(requested);
  useEffect(() => {
    if (previousArticle.current === requested) return;
    previousArticle.current = requested;
    document.getElementById('wiki-article-title')?.focus({preventScroll: true});
    document.getElementById('wiki-reader')?.scrollIntoView({block: 'start'});
  }, [requested]);
  const article = visible.find(item => item.id === requested) || visible[0];
  const missing = requested && !wikiArticles.some(item => item.id === requested);
  const readingMinutes = article ? Math.max(1, Math.ceil(article.points.flat().join(' ').split(/\s+/).length / 160)) : 0;
  function openArticle(id: string) {
    setQuery(''); setCategory(wikiArticles.find(item => item.id === id)?.category || 'all'); setParams({article: id});
  }
  return <PageLayout icon={BookOpen} title="Wiki" description="Знания о панели: от первого подключения до уверенного управления сетью">
    <div className="wiki-page">
      <nav className="settings-navigation wiki-navigation" aria-label="Темы Wiki">
        <div className="wiki-toolbar"><div className="settings-categories wiki-category-list">
          <button type="button" className={`settings-category ${category === 'all' ? 'is-active' : ''}`} aria-pressed={category === 'all'} onClick={() => setCategory('all')}>Все темы</button>
          {wikiCategories.map(item => <button type="button" key={item.id} className={`settings-category ${category === item.id ? 'is-active' : ''}`} aria-pressed={category === item.id} onClick={() => setCategory(item.id)}>{item.title}</button>)}
        </div><div className="wiki-search"><Search size={17} aria-hidden="true" /><input type="search" value={query} onChange={event => { setQuery(event.target.value); setCategory("all"); }} aria-label="Поиск по Wiki" placeholder="Поиск по разделу" />{query && <button type="button" aria-label="Очистить поиск" onClick={() => setQuery('')}><X size={17} /></button>}</div></div>
      </nav>
      <p className="wiki-result-count" role="status">{query.trim() ? `Найдено статей: ${visible.length}` : `В справочнике: ${visible.length} статей`}</p>
      {!visible.length ? <section className="ui-card wiki-empty"><Search size={32} /><h2>Ответ пока не найден</h2><p>Попробуйте более короткий запрос или выберите другую тему.</p><button type="button" className="ui-button ui-button-secondary" onClick={() => {setQuery(''); setCategory('all');}}>Показать все статьи</button></section> : !requested ? <section className="panel-grid wiki-board">
        {visible.map(item => <article key={item.id} className="panel-box">
          <h2>{item.title}</h2><p>{item.intro}</p>
          <footer><button className="ui-button ui-button-secondary" onClick={()=>openArticle(item.id)}>Читать <ArrowRight size={16}/></button>
          {item.path !== '/wiki' && <Link className="panel-action" to={item.path}>В панель <ArrowUpRight size={16}/></Link>}</footer>
        </article>)}
      </section> : <div className="wiki-layout">
        <nav className="wiki-index" aria-label="Статьи Wiki"><button className="panel-action" onClick={()=>setCategory("all")}>Все статьи</button>{wikiCategories.map(group => {
          const articles = visible.filter(item => item.category === group.id);
          return articles.length > 0 && <div key={group.id} className="wiki-index-group"><p>{group.title}</p>{articles.map(item => <Link key={item.id} to={{pathname: '/wiki', search: `?article=${item.id}`}} aria-current={article?.id === item.id ? 'page' : undefined}><span>{item.title}</span><ChevronRight size={14} /></Link>)}</div>;
        })}</nav>
        {article && <article id="wiki-reader" className="wiki-reader ui-card">
          {missing && <p className="wiki-missing" role="status">Статья по этой ссылке не найдена. Выберите нужную в оглавлении.</p>}
          <header className="wiki-article-header"><div className="wiki-article-meta"><span>{wikiCategories.find(item => item.id === article.category)?.title}</span><span><Clock3 size={13} />{readingMinutes} мин чтения</span></div><h2 id="wiki-article-title" tabIndex={-1}>{article.title}</h2><p>{article.intro}</p>
            <div className="wiki-article-actions">{article.path !== '/wiki' && <Link to={article.path} className="ui-button ui-button-primary">Открыть в панели <ArrowUpRight size={15} /></Link>}<Link to={`/wiki?article=${article.id}`} className="wiki-permalink">Постоянная ссылка на статью <ArrowUpRight size={14} /></Link></div>
          </header>
          <nav className="wiki-outline" aria-label="В этой статье"><b>В этой статье</b>{article.points.map(([title], index) => <button key={title} type="button" onClick={() => {const section = document.getElementById(`wiki-${article.id}-${index}`); section?.scrollIntoView({block: 'start'}); section?.focus({preventScroll: true});}}>{String(index + 1).padStart(2, '0')}<span>{title}</span></button>)}</nav>
          <div className="wiki-article-body">{article.points.map(([title, text], index) => <section key={title} id={`wiki-${article.id}-${index}`} tabIndex={-1}><div className="wiki-step-number">{String(index + 1).padStart(2, '0')}</div><div><h3>{title}</h3><p>{text}</p></div></section>)}</div>
          <footer className="wiki-related"><h3>Читайте также</h3>{wikiArticles.filter(item => item.category === article.category && item.id !== article.id).slice(0, 3).map(item => <button type="button" key={item.id} onClick={() => openArticle(item.id)}>{item.title}<ArrowRight size={15} /></button>)}<a href="https://github.com/tro9n4ik/md-next" target="_blank" rel="noopener noreferrer">Документация проекта на GitHub<ArrowUpRight size={15} /></a></footer>
        </article>}
      </div>}
    </div>
  </PageLayout>;
}
