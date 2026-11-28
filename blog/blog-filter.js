// Tag filters for the blog index. Tags come from each entry's data-tags
// attribute, so new posts add their tags to the filter row automatically.
(function () {
  var bar = document.querySelector('.blog-filters');
  var entries = Array.prototype.slice.call(document.querySelectorAll('.blog-entry'));
  if (!bar || !entries.length) return;

  var tagsOf = function (el) { return split(el.dataset.tags); };
  var empty = document.querySelector('.blog-empty');
  var split = function (value) {
    return (value || '').split(',').map(function (t) { return t.trim().toLowerCase(); }).filter(Boolean);
  };
  // Filters named on the bar always show (in that order); other post tags follow.
  var tags = split(bar.dataset.tags);
  entries.forEach(function (el) {
    tagsOf(el).forEach(function (t) { if (tags.indexOf(t) < 0) tags.push(t); });
  });
  if (!tags.length) return;

  var buttons = ['all'].concat(tags).map(function (tag) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'blog-filter';
    b.textContent = tag;
    b.dataset.tag = tag;
    b.addEventListener('click', function () { apply(tag, true); });
    bar.appendChild(b);
    return b;
  });
  bar.hidden = false;

  function apply(tag, push) {
    var first = true;
    entries.forEach(function (el) {
      var show = tag === 'all' || tagsOf(el).indexOf(tag) >= 0;
      el.hidden = !show;
      el.classList.toggle('is-first', show && first);
      if (show) first = false;
    });
    if (empty) empty.hidden = !first;
    buttons.forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.tag === tag)); });
    if (push && history.replaceState) {
      var url = new URL(location.href);
      if (tag === 'all') url.searchParams.delete('tag'); else url.searchParams.set('tag', tag);
      history.replaceState(null, '', url);
    }
  }

  var initial = new URLSearchParams(location.search).get('tag');
  apply(initial && tags.indexOf(initial.toLowerCase()) >= 0 ? initial.toLowerCase() : 'all', false);
})();
