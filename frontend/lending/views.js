const conditions = {
  new: "Новое", good: "Хорошее", fair: "Удовлетворительное", damaged: "Повреждено",
};
const copyStatuses = {
  available: "Доступен", reserved: "Забронирован", loaned: "Выдан", damaged: "Повреждён", written_off: "Списан",
};
const reservationStatuses = {
  waiting: "В очереди", ready: "Готова к получению", fulfilled: "Выдана", cancelled: "Отменена", expired: "Истекла",
};
const loanStatuses = { active: "На руках", overdue: "Просрочена", returned: "Возвращена" };
const violations = { overdue: "Просрочка", damage: "Повреждение" };
const tones = {
  available: "ready", ready: "ready", active: "ready", waiting: "warn", reserved: "warn", loaned: "warn",
  damaged: "danger", overdue: "danger", damage: "danger",
};

const dateFormat = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
const date = value => value ? dateFormat.format(new Date(value)) : "—";
const numberField = (name, label, value = "", required = true, max = Number.MAX_SAFE_INTEGER) =>
  ({ name, label, value, required, type: "number", max });
const selectField = (name, label, options, value = "", emptyLabel = "Все") =>
  ({ name, label, options, value, emptyLabel });
const conditionField = (value = "good") => selectField("condition", "Состояние", conditions, value, null);

function stacked(value, detail) {
  const cell = document.createElement("div");
  cell.append(value ?? "—");
  if (detail) {
    const line = document.createElement("span");
    line.className = "lending-detail";
    line.append(detail);
    cell.append(line);
  }
  return cell;
}

function pill(value, labels) {
  const span = document.createElement("span");
  span.className = "lending-pill";
  span.dataset.tone = tones[value] || "";
  span.textContent = labels[value] || value;
  return span;
}

function issue({ reader_id, copy_id, reservation_id } = {}) {
  return {
    label: "Выдать", title: "Выдать экземпляр", path: "/lending/loans", method: "POST",
    context: reservation_id ? `По готовой брони № ${reservation_id}` : "",
    fields: [
      numberField("reader_id", "ID читателя", reader_id),
      numberField("copy_id", "ID экземпляра", copy_id),
      numberField("reservation_id", "ID готовой брони (если есть)", reservation_id, false),
    ],
    success: "Выдача оформлена", nextView: "loans",
  };
}

function editCopy(copy) {
  return {
    label: "Изменить", title: "Изменить экземпляр", context: copy.inventory_code,
    path: `/lending/copies/${copy.id}`, method: "PATCH",
    fields: [
      conditionField(copy.condition),
      selectField("status", "Статус", {
        available: copyStatuses.available, damaged: copyStatuses.damaged, written_off: copyStatuses.written_off,
      }, copy.status, null),
    ],
    success: "Экземпляр обновлён",
  };
}

function cancel(row) {
  return {
    label: "Отменить", title: `Отменить бронь № ${row.id}?`, context: `Издание № ${row.book_id}`,
    method: "POST", path: `/lending/reservations/${row.id}/cancel`, success: "Бронь отменена",
  };
}

function returnLoan(row) {
  return {
    label: "Вернуть", title: `Возврат выдачи № ${row.id}`, context: `Экземпляр № ${row.copy_id}`,
    method: "POST", path: `/lending/loans/${row.id}/return`, success: "Возврат оформлен", nextView: "history",
    fields: [
      conditionField(row.condition_at_issue),
      { name: "note", label: "Примечание (необязательно)", type: "textarea" },
    ],
  };
}

function extend(row) {
  return {
    label: "Продлить", title: `Продлить выдачу № ${row.id}?`,
    context: `Добавить 14 дней к текущему сроку ${date(row.due_at)}.`,
    method: "POST", path: `/lending/loans/${row.id}/extend`, success: "Выдача продлена",
  };
}

function reservationAdd() {
  return {
    label: "Забронировать", title: "Забронировать издание", path: "/lending/reservations", method: "POST",
    fields: [numberField("book_id", "ID издания")],
    success: row => row.status === "ready" ? "Бронь готова к получению" : `Бронь создана. Место в очереди — ${row.queue_position}.`,
  };
}

function copiesAdd() {
  return {
    label: "Добавить экземпляры", title: "Добавить экземпляры", path: "/lending/copies", method: "POST",
    fields: [
      numberField("book_id", "ID издания"),
      numberField("quantity", "Количество", 1, true, 1000), conditionField(),
    ],
    success: result => `Добавлено экземпляров — ${result.items.length}.`,
  };
}

const readerName = reader => [reader.last_name, reader.first_name, reader.middle_name].filter(Boolean).join(" ") || reader.username;
const readerId = () => numberField("reader_id", "ID читателя", "", false);
const bookId = () => numberField("book_id", "ID издания", "", false);
const actions = (items, open) => {
  if (!items.length) return "—";
  const box = document.createElement("div");
  box.className = "lending-row-actions";
  for (const action of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = action.label;
    button.addEventListener("click", () => open(action));
    box.append(button);
  }
  return box;
};

export function viewsFor(staff, book, open) {
  const loanPath = staff ? "/lending/loans" : "/lending/loans/my";
  const loanColumns = [
    ["Издание", row => book(row.book_id)],
    ["Выдача", row => stacked(`№ ${row.id}`, `Экземпляр № ${row.copy_id}`)],
    ...(staff ? [["Читатель", row => String(row.reader_id)]] : []),
    ["Выдана", row => date(row.issued_at)],
  ];
  const readerFilter = staff ? [readerId()] : [];
  const views = {
    copies: {
      label: "Экземпляры", title: "Экземпляры", path: "/lending/copies",
      filters: [bookId(), selectField("status", "Статус", copyStatuses)],
      primary: copiesAdd(),
      columns: [
        ["Инвентарный номер", row => stacked(row.inventory_code, `ID ${row.id}`)],
        ["Издание", row => book(row.book_id)],
        ["Состояние", row => conditions[row.condition]],
        ["Статус", row => pill(row.status, copyStatuses)],
        ["Действия", row => actions([
          ...(["available", "damaged"].includes(row.status) ? [editCopy(row)] : []),
          ...(row.status === "available" ? [issue({ copy_id: row.id })] : []),
        ], open)],
      ],
    },
    reservations: {
      label: staff ? "Брони" : "Мои брони", title: staff ? "Брони читателей" : "Мои брони",
      path: staff ? "/lending/reservations" : "/lending/reservations/my",
      filters: [...(staff ? [readerId(), bookId()] : []), selectField("status", "Статус", reservationStatuses)],
      primary: staff ? null : reservationAdd(),
      columns: [
        ["Издание", row => book(row.book_id)],
        ["Бронь", row => stacked(`№ ${row.id}`, row.copy_id ? `Экземпляр № ${row.copy_id}` : "")],
        ...(staff ? [["Читатель", row => String(row.reader_id)]] : []),
        ["Статус", row => stacked(pill(row.status, reservationStatuses),
          row.queue_position ? `Место в очереди — ${row.queue_position}` : "")],
        ["Получить до", row => row.status === "ready" ? date(row.expires_at) : "—"],
        ["Действия", row => {
          const ready = row.status === "ready" && Date.parse(row.expires_at) > Date.now();
          const available = staff ? ready : ready || row.status === "waiting";
          return actions(available ? [staff ? issue({ ...row, reservation_id: row.id }) : cancel(row)] : [], open);
        }],
      ],
    },
    loans: {
      label: staff ? "Выдачи" : "Мои выдачи", title: staff ? "Текущие выдачи" : "Мои выдачи", path: loanPath,
      filters: [...readerFilter, selectField("status", "Статус", { active: "Активные", overdue: "Просроченные" }, "active", null)],
      primary: staff ? issue() : null,
      columns: [
        ...loanColumns,
        ["Вернуть до", row => stacked(date(row.due_at), pill(row.status, loanStatuses))],
        ["Действия", row => actions([
          ...(staff ? [returnLoan(row)] : []),
          ...(row.status === "active" && row.extension_count === 0 ? [extend(row)] : []),
        ], open)],
      ],
    },
    history: {
      label: "История", title: "История выдач", path: loanPath, fixed: { status: "returned" }, filters: readerFilter,
      columns: [
        ...loanColumns,
        ["Возвращена", row => date(row.returned_at)],
        ["При возврате", row => stacked(conditions[row.condition_at_return], row.return_note)],
      ],
    },
    violations: {
      label: "Нарушения", title: staff ? "Нарушения читателей" : "Мои нарушения",
      path: staff ? "/lending/violations" : "/lending/violations/my",
      filters: staff ? [readerId(), selectField("kind", "Вид", violations)] : [],
      columns: [
        ["Вид", row => pill(row.kind, violations)],
        ["Выдача", row => `№ ${row.loan_id}`],
        ...(staff ? [["Читатель", row => String(row.reader_id)]] : []),
        ["Дата", row => date(row.created_at)],
        ["Примечание", row => row.note || "—"],
      ],
    },
    readers: {
      label: "Читатели", title: "Читатели", path: "/users/readers",
      filters: [{ name: "q", label: "Имя, логин или почта", type: "search" }],
      columns: [
        ["Читатель", row => stacked(readerName(row), `@${row.username}`)],
        ["ID", row => String(row.id)],
        ["Действия", row => actions([{
          label: "Сводка", title: readerName(row), context: `Читатель № ${row.id}`,
          path: `/lending/readers/${row.id}/summary`,
        }], open)],
      ],
    },
  };
  if (staff) return views;
  const { reservations: ownReservations, loans, history, violations: ownViolations } = views;
  return { reservations: ownReservations, loans, history, violations: ownViolations };
}
