let root;

function scrollToSection(target) {
  const section = root.querySelector(`#${CSS.escape(target)}`);
  if (!section) return;
  section.scrollIntoView({behavior: 'smooth', block: 'start'});
}

export function mount(rootElement) {
  root = rootElement;
  const links = Array.from(root.querySelectorAll('.doc-toc a[data-doc-target]'));
  const sections = links.map((link) => root.querySelector(`#${CSS.escape(link.dataset.docTarget)}`)).filter(Boolean);
  const setActive = (id) => {
    links.forEach((link) => link.classList.toggle('active', link.dataset.docTarget === id));
  };
  links.forEach((link) => link.addEventListener('click', (event) => {
    event.preventDefault();
    setActive(link.dataset.docTarget);
    scrollToSection(link.dataset.docTarget);
  }));
  if ('IntersectionObserver' in window && sections.length) {
    const observer = new IntersectionObserver((entries) => {
      const visible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible.length) setActive(visible[0].target.id);
    }, {rootMargin: '-15% 0px -70% 0px', threshold: 0});
    sections.forEach((section) => observer.observe(section));
  }
  if (sections.length) setActive(sections[0].id);
  return {};
}
