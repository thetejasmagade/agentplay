// The shop's catalogue and cart, kept in the browser's local storage.
const PRODUCTS = [
  { id: "apple", name: "Apple", price: 1.2 },
  { id: "bread", name: "Bread", price: 2.5 },
  { id: "milk", name: "Milk", price: 0.99 },
];

function cart() {
  return JSON.parse(localStorage.getItem("cart") || "{}");
}

function save(c) {
  localStorage.setItem("cart", JSON.stringify(c));
  updateCount();
}

function addToCart(id) {
  const c = cart();
  c[id] = (c[id] || 0) + 1;
  save(c);
}

function updateCount() {
  const el = document.getElementById("count");
  if (el) el.textContent = Object.values(cart()).reduce((a, b) => a + b, 0);
}
