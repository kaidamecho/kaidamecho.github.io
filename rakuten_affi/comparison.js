(() => {
  const table = document.querySelector('.comparison-table');
  if (!table) return;
  const tbody = table.tBodies[0];
  const controls = document.querySelector('.sort-controls');
  const select = document.querySelector('#comparison-sort');
  const status = document.querySelector('#sort-status');
  const tabs = Array.from(document.querySelectorAll('[data-sort]'));
  const rows = Array.from(tbody.rows);
  controls.hidden = false;
  const order = () => {
    const key = select.value;
    const descending = key === 'rating' || key === 'reviews';
    const value = row => row.dataset[key] === '' ? null : Number(row.dataset[key]);
    rows.sort((a, b) => {
      const x = value(a), y = value(b);
      if (x === null && y !== null) return 1;
      if (x !== null && y === null) return -1;
      if (x !== null && y !== null && x !== y) return descending ? y - x : x - y;
      return Number(a.dataset.rank) - Number(b.dataset.rank);
    });
    const fragment = document.createDocumentFragment();
    rows.forEach(row => fragment.appendChild(row));
    tbody.appendChild(fragment);
    tabs.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.sort === key)));
    status.textContent = `${select.options[select.selectedIndex].text}で${rows.length}件を表示`;
  };
  select.addEventListener('change', order);
  tabs.forEach(button => button.addEventListener('click', () => {select.value = button.dataset.sort; order();}));
  if (select.value !== 'rank') order();
  const openDetail = () => {
    if (!/^#item\d+$/.test(location.hash)) return;
    const target = document.getElementById(location.hash.slice(1));
    const detail = target?.querySelector('.item-details');
    if (detail) detail.open = true;
  };
  window.addEventListener('hashchange', openDetail);
  openDetail();
})();
