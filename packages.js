(() => {
  function initializePackages() {
    const unitPrice = 20;
    const currency = new Intl.NumberFormat('en-CA', {
      style: 'currency', currency: 'CAD', maximumFractionDigits: 0
    });
    const picker = document.getElementById('package-picker');
    const quantities = picker.elements.namedItem('quantity');
    const frequencies = picker.elements.namedItem('frequency');
    const cards = picker.querySelectorAll('article[data-quantity]');
    const status = document.getElementById('frequency-status');
    const dialog = document.getElementById('package-dialog');
    const content = document.getElementById('inquiry-content');
    const inlineMount = document.getElementById('inline-inquiry');
    const modalMount = document.getElementById('modal-inquiry');
    const trigger = document.querySelector('[data-open-package]');
    const closeButton = dialog.querySelector('[data-close-dialog]');
    const editButton = content.querySelector('[data-edit-selection]');
    const inquiry = document.getElementById('inquiry-form');
    const fields = document.getElementById('inquiry-fields');
    const submit = document.getElementById('send-inquiry');
    const submitLabel = submit.textContent;
    const error = document.getElementById('inquiry-error');
    const success = document.getElementById('inquiry-success');
    const preview = document.getElementById('inquiry-draft-note');
    const appLink = document.getElementById('open-local-app');
    const fileNote = document.getElementById('file-preview-note');
    const isFile = location.protocol === 'file:';
    let lastAttempt;
    let sending = false;
    let editingSelection = false;

    function setSelection(quantity, frequency) {
      if (['1', '5', '20', '100'].includes(quantity)) quantities.value = quantity;
      if (['once', 'monthly'].includes(frequency)) frequencies.value = frequency;
    }

    function currentPlan() {
      const quantity = Number(quantities.value);
      const frequency = frequencies.value;
      const monthly = frequency === 'monthly';
      const price = currency.format(quantity * unitPrice);
      return {
        quantity, frequency, price,
        count: quantity === 1 ? '1 review' : quantity + ' reviews',
        schedule: monthly ? 'Monthly' : 'One-time',
        period: monthly ? 'per month' : 'one time',
        total: price + ' CAD' + (monthly ? ' per month' : ''),
        equation: quantity + ' × ' + currency.format(unitPrice) + ' CAD per review'
      };
    }

    function showPlan(plan) {
      document.getElementById('plan-description').textContent =
        plan.count + ' · ' + plan.schedule + ' · ' + plan.total;
    }

    function updateEstimate(announce = false) {
      const plan = currentPlan();
      for (const card of cards) {
        card.querySelector('[data-period]').textContent = plan.period;
        card.querySelector('[data-price]').textContent = currency.format(unitPrice * Number(card.dataset.quantity));
      }
      document.getElementById('estimate-total').textContent = plan.price;
      document.getElementById('estimate-period').textContent = 'CAD ' + plan.period;
      document.getElementById('estimate-equation').textContent = plan.equation;
      if (!sending && success.hidden) showPlan(plan);
      if (isFile) {
        const destination = new URL('http://127.0.0.1:8765/');
        destination.searchParams.set('quantity', String(plan.quantity));
        destination.searchParams.set('frequency', plan.frequency);
        destination.hash = 'packages';
        if (fileNote) fileNote.querySelector('a').href = destination.href;
        destination.hash = 'contact';
        appLink.href = destination.href;
      }
      if (announce) status.textContent = plan.count + ', ' + plan.schedule + ', ' + plan.total + '.';
    }

    function readyForInquiry() {
      editButton.hidden = false;
      document.getElementById('receipt-reference').textContent = '';
      error.textContent = '';
      success.hidden = true;
      fields.hidden = false;
      submit.hidden = false;
      inquiry.hidden = isFile;
      preview.hidden = !isFile;
      showPlan(currentPlan());
    }

    function openInquiry() {
      if (sending || dialog.open) return;
      editingSelection = false;
      modalMount.append(content);
      dialog.showModal();
      if (!success.hidden) success.focus();
      else (isFile ? appLink : inquiry.elements.namedItem('business')).focus();
    }

    function focusSelection() {
      location.hash = 'packages';
      document.getElementById('packages').scrollIntoView({block: 'start'});
      picker.querySelector('input[name="quantity"]:checked').focus({preventScroll: true});
    }

    function requestId() {
      if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      bytes[6] = (bytes[6] & 15) | 64;
      bytes[8] = (bytes[8] & 63) | 128;
      const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
      return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
    }

    function setSending(value) {
      sending = value;
      trigger.disabled = value;
      submit.disabled = value;
      closeButton.disabled = value;
      editButton.disabled = value;
      fields.inert = value;
      inquiry.setAttribute('aria-busy', String(value));
      submit.textContent = value ? 'Sending inquiry…' : submitLabel;
    }

    async function sendInquiry(event) {
      event.preventDefault();
      if (isFile || sending || !success.hidden) return;
      const selectedPlan = currentPlan();
      const business = inquiry.elements.namedItem('business');
      const payload = {
        business: business.value.trim(),
        email: inquiry.elements.namedItem('email').value.trim(),
        question: inquiry.elements.namedItem('question').value.trim(),
        quantity: selectedPlan.quantity,
        frequency: selectedPlan.frequency
      };
      business.setCustomValidity(payload.business.length < 2 ? 'Enter a business name with at least two characters.' : '');
      if (!inquiry.reportValidity()) return;
      const fingerprint = JSON.stringify(payload);
      showPlan(selectedPlan);
      if (lastAttempt?.fingerprint !== fingerprint) lastAttempt = {fingerprint, id: requestId()};
      error.textContent = '';
      setSending(true);
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 20000);
      let focusAfterResponse = submit;
      try {
        const response = await fetch('/api/inquiries', {
          method: 'POST',
          headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
          body: JSON.stringify({...payload, requestId: lastAttempt.id}),
          signal: controller.signal
        });
        const result = await response.json();
        if (response.status === 400 && typeof result?.error === 'string' && result.error.trim()) {
          error.textContent = result.error;
          const invalidField = result.error.toLowerCase().match(/\b(business|email|question)\b/);
          if (invalidField) focusAfterResponse = inquiry.elements.namedItem(invalidField[1]);
          return;
        }
        if (response.status === 409) {
          lastAttempt = null;
          error.textContent = 'That request reference is already in use. Send your inquiry again to get a new reference.';
          return;
        }
        if (!response.ok || typeof result?.reference !== 'string' || !result.reference.trim()) {
          throw new Error('Missing receipt');
        }
        document.getElementById('receipt-reference').textContent = result.reference;
        inquiry.reset();
        lastAttempt = null;
        fields.hidden = true;
        submit.hidden = true;
        editButton.hidden = true;
        success.hidden = false;
        focusAfterResponse = success;
      } catch {
        error.textContent = 'We couldn’t confirm your inquiry. Your details are still here. Please try again.';
      } finally {
        window.clearTimeout(timer);
        setSending(false);
        if (success.hidden) showPlan(currentPlan());
        focusAfterResponse.focus();
      }
    }

    function savePackage() {
      const plan = currentPlan();
      const summary = [
        'RatingFixed.ca',
        'Google review package summary',
        '',
        'Package: ' + plan.count,
        'Billing frequency: ' + plan.schedule,
        'Unit price: ' + currency.format(unitPrice) + ' CAD per review',
        'Package total: ' + plan.total,
        ''
      ].join('\r\n');
      const url = URL.createObjectURL(new Blob([summary], {type: 'text/plain;charset=utf-8'}));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'ratingfixed.ca-' + plan.schedule.toLowerCase() + '-' + plan.quantity + '-review-package.txt';
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
      status.textContent = 'Your package summary is ready to download.';
    }

    const menu = document.querySelector('.mobile-nav');
    for (const link of document.querySelectorAll('.mast nav a')) {
      link.addEventListener('click', () => {
        menu.open = false;
      });
    }
    document.addEventListener('click', event => {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    menu.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        menu.open = false;
        menu.querySelector('summary').focus();
      }
    });

    const params = new URLSearchParams(location.search);
    setSelection(params.get('quantity'), params.get('frequency'));
    readyForInquiry();
    updateEstimate();
    window.addEventListener('pageshow', () => updateEstimate());
    picker.addEventListener('change', () => updateEstimate(true));
    for (const link of document.querySelectorAll('[data-set-frequency][data-set-quantity]')) {
      link.addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        setSelection(link.dataset.setQuantity, link.dataset.setFrequency);
        updateEstimate(true);
        requestAnimationFrame(() => {
          picker.querySelector('input[name="quantity"]:checked').focus({preventScroll: true});
        });
      });
    }
    if (fileNote) fileNote.hidden = !isFile;
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-controls', dialog.id);
    trigger.addEventListener('click', openInquiry);
    document.querySelector('[data-save-package]').addEventListener('click', savePackage);
    inquiry.addEventListener('submit', sendInquiry);
    inquiry.elements.namedItem('business').addEventListener('input', event => event.target.setCustomValidity(''));
    closeButton.addEventListener('click', () => { if (!sending) dialog.close(); });
    editButton.addEventListener('click', () => {
      if (sending) return;
      if (dialog.open) {
        editingSelection = true;
        dialog.close();
      } else {
        focusSelection();
      }
    });
    content.querySelector('[data-done]').addEventListener('click', () => {
      if (dialog.open) {
        dialog.close();
        readyForInquiry();
      } else {
        readyForInquiry();
        inquiry.elements.namedItem('business').focus();
      }
    });
    dialog.addEventListener('cancel', event => { if (sending) event.preventDefault(); });
    dialog.addEventListener('click', event => {
      if (sending || event.target !== dialog) return;
      const bounds = dialog.getBoundingClientRect();
      const outside = event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom;
      if (outside) dialog.close();
    });
    dialog.addEventListener('close', () => {
      inlineMount.append(content);
      if (editingSelection) focusSelection();
      else trigger.focus({preventScroll: true});
      editingSelection = false;
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initializePackages, {once: true});
  } else {
    initializePackages();
  }
})();
