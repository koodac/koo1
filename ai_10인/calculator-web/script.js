const display = document.getElementById("display");
const historyEl = document.getElementById("history");
const buttons = document.querySelector(".buttons");

let current = "0";
let previous = "";
let operator = "";
let justCalculated = false;

function updateDisplay() {
  display.value = current;
  historyEl.textContent = previous && operator ? `${previous} ${operator}` : "";
}

function inputNumber(value) {
  if (justCalculated) {
    current = value;
    justCalculated = false;
    return;
  }
  current = current === "0" ? value : current + value;
}

function inputDot() {
  if (justCalculated) {
    current = "0.";
    justCalculated = false;
    return;
  }
  if (!current.includes(".")) current += ".";
}

function setOperator(nextOp) {
  if (operator && !justCalculated) {
    calculate();
  }
  previous = current;
  operator = nextOp;
  justCalculated = true;
}

function clearAll() {
  current = "0";
  previous = "";
  operator = "";
  justCalculated = false;
}

function deleteOne() {
  if (justCalculated) return;
  current = current.length === 1 ? "0" : current.slice(0, -1);
}

function toggleSign() {
  if (current === "0") return;
  current = current.startsWith("-") ? current.slice(1) : `-${current}`;
}

function percent() {
  current = String(Number(current) / 100);
}

function calculate() {
  if (!operator || !previous) return;
  const a = Number(previous);
  const b = Number(current);
  let result = 0;

  switch (operator) {
    case "+":
      result = a + b;
      break;
    case "-":
      result = a - b;
      break;
    case "*":
      result = a * b;
      break;
    case "/":
      if (b === 0) {
        current = "Error";
        previous = "";
        operator = "";
        justCalculated = true;
        return;
      }
      result = a / b;
      break;
    default:
      return;
  }

  current = String(Number(result.toFixed(10)));
  previous = "";
  operator = "";
  justCalculated = true;
}

buttons.addEventListener("click", (event) => {
  const target = event.target.closest("button");
  if (!target) return;

  const value = target.dataset.value;
  const action = target.dataset.action;

  if (value) {
    if ("0123456789".includes(value)) inputNumber(value);
    else if (value === ".") inputDot();
    else setOperator(value);
  } else if (action) {
    if (action === "clear") clearAll();
    if (action === "delete") deleteOne();
    if (action === "sign") toggleSign();
    if (action === "percent") percent();
    if (action === "equals") calculate();
  }

  updateDisplay();
});

window.addEventListener("keydown", (event) => {
  const key = event.key;
  if ("0123456789".includes(key)) inputNumber(key);
  else if (key === ".") inputDot();
  else if (["+", "-", "*", "/"].includes(key)) setOperator(key);
  else if (key === "Enter" || key === "=") calculate();
  else if (key === "Backspace") deleteOne();
  else if (key === "Escape") clearAll();
  else return;

  updateDisplay();
});

updateDisplay();
