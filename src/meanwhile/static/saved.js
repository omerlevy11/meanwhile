"use strict";
// The visitor's study list: events they saved, kept in this browser's localStorage and nowhere
// else. Each has an id, a label (null when unnamed) and a readable date; newest first.
const savedEvents = (() => {
  const KEY = "meanwhile.saved";
  const isEvent = (item) => /^Q[1-9][0-9]*$/.test(item?.id) && typeof item.date === "string";

  function all() {
    try {
      const items = JSON.parse(localStorage.getItem(KEY));
      return Array.isArray(items) ? items.filter(isEvent) : [];
    } catch {
      return []; // storage is blocked, or holds something that isn't ours
    }
  }

  // False when the browser refuses to store, as with blocked site data or a full disk.
  function store(items) {
    try {
      localStorage.setItem(KEY, JSON.stringify(items));
      return true;
    } catch {
      return false;
    }
  }

  const has = (id) => all().some((item) => item.id === id);
  const remove = (id) => store(all().filter((item) => item.id !== id));
  function add({ id, label, date }) {
    // Browsers may clear the storage of sites that aren't visited for a while, unless asked not to.
    navigator.storage?.persist?.().catch(() => {});
    return store([{ id, label, date: date.display }, ...all().filter((item) => item.id !== id)]);
  }

  return { all, has, add, remove };
})();
