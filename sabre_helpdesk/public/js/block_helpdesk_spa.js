document.addEventListener('click', function (e) {
    const a = e.target.closest('a');
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (href === '/helpdesk' || href.startsWith('/helpdesk/')) {
        e.preventDefault();
        e.stopImmediatePropagation();
        frappe.set_route('List', 'HD Ticket');
    }
}, true);
