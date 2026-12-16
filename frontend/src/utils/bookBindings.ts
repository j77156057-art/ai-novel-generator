// 封面是本机显示偏好。创建时间可区分 SQLite 删除后重新分配的相同编号。
export const bindings = [
  { name: "mist", label: "远山", paper: true },
  { name: "harbour", label: "灯塔" },
  { name: "orchard", label: "春枝", paper: true },
  { name: "celestial", label: "星轨" },
  { name: "express", label: "山间列车" },
  { name: "midnight", label: "夜雨" },
  { name: "0", label: "松林" },
  { name: "1", label: "望月" },
  { name: "2", label: "暮色" },
  { name: "3", label: "晚城" },
  { name: "4", label: "潮汐" },
  { name: "5", label: "山谷" },
];

type Book = {id: number; created_at?: string | null};
export function coverKey(p: Book) {
  return `bookshelf:cover:${p.id}:${p.created_at || ""}`;
}

export function coverName(book: Book) {
  try {
    const name = localStorage.getItem(coverKey(book));
    if (name && bindings.some(b => b.name === name)) return name;
  } catch { /* 本机禁用存储时沿用默认插画 */ }
  return bindings[book.id % bindings.length].name;
}
