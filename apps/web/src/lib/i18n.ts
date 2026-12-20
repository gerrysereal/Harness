export type Locale = "id" | "en";

export const DEFAULT_LOCALE: Locale = "id";

export interface Messages {
  appName: string;
  tagline: string;
  statusReady: string;
  loginTitle: string;
  signupTitle: string;
  emailLabel: string;
  passwordLabel: string;
  nameLabel: string;
  loginSubmit: string;
  signupSubmit: string;
  submitting: string;
  noAccountPrompt: string;
  haveAccountPrompt: string;
  logout: string;
  newChat: string;
  emptyChats: string;
  loading: string;
  exportData: string;
  deleteAccount: string;
  confirmDelete: string;
  searchChats: string;
  noModels: string;
  composerPlaceholder: string;
  send: string;
  stop: string;
  regenerate: string;
  edit: string;
  save: string;
  cancel: string;
  copy: string;
  copied: string;
  streaming: string;
  selectChatPrompt: string;
  attachFile: string;
  uploading: string;
  detach: string;
  modelSawTitle: string;
  truncatedLabel: string;
  fullLabel: string;
  queuePrefix: string;
  usageLink: string;
  usageTitle: string;
  dailyQuota: string;
  rateLimitLabel: string;
  byModelTitle: string;
  recentUsageTitle: string;
  emptyUsage: string;
  backToChat: string;
  keysLink: string;
  keysTitle: string;
  createKey: string;
  keyNamePlaceholder: string;
  revoke: string;
  revoked: string;
  copyOnceHint: string;
  adminLink: string;
  adminTitle: string;
  usersTab: string;
  modelsTab: string;
  usageTab: string;
  addModel: string;
  disable: string;
  enable: string;
  toolsTab: string;
  toolCalculator: string;
  toolWebFetch: string;
  toolWebSearch: string;
  welcomeGreeting: string;
  welcomeSub: string;
  thinkingLabel: string;
  discoverModels: string;
  deleteLabel: string;
  starter1: string;
  starter2: string;
  starter3: string;
  providersTab: string;
  addAndSync: string;
  syncNow: string;
  syncing: string;
}

const DICTIONARY: Record<Locale, Messages> = {
  id: {
    appName: "Harness",
    tagline: "Asisten AI serbaguna untuk percakapan, baca berkas, dan alat kerja.",
    statusReady: "Sistem siap digunakan",
    loginTitle: "Masuk ke Harness",
    signupTitle: "Buat akun Harness",
    emailLabel: "Email",
    passwordLabel: "Kata sandi",
    nameLabel: "Nama tampilan",
    loginSubmit: "Masuk",
    signupSubmit: "Daftar",
    submitting: "Memproses...",
    noAccountPrompt: "Belum punya akun? Daftar",
    haveAccountPrompt: "Sudah punya akun? Masuk",
    logout: "Keluar",
    newChat: "Percakapan baru",
    emptyChats: "Belum ada percakapan. Mulai percakapan pertama Anda.",
    loading: "Memuat ruang kerja...",
    exportData: "Ekspor data",
    deleteAccount: "Hapus akun",
    confirmDelete: "Hapus akun dan seluruh percakapan secara permanen?",
    searchChats: "Cari percakapan...",
    noModels: "Belum ada model aktif",
    composerPlaceholder: "Tulis pesan untuk Harness...",
    send: "Kirim",
    stop: "Hentikan",
    regenerate: "Ulangi",
    edit: "Sunting",
    save: "Simpan & kirim",
    cancel: "Batal",
    copy: "Salin",
    copied: "Tersalin",
    streaming: "Menunggu respons model...",
    selectChatPrompt: "Pilih percakapan atau buat yang baru untuk mulai.",
    attachFile: "Lampirkan berkas",
    uploading: "Mengunggah...",
    detach: "Lepas",
    modelSawTitle: "Yang dilihat model",
    truncatedLabel: "Terpotong",
    fullLabel: "Utuh",
    queuePrefix: "Antrean #",
    usageLink: "Pemakaian",
    usageTitle: "Pemakaian & Kuota",
    dailyQuota: "Kuota token harian",
    rateLimitLabel: "Batas laju",
    byModelTitle: "Ringkasan per model",
    recentUsageTitle: "Riwayat permintaan terbaru",
    emptyUsage: "Belum ada catatan pemakaian.",
    backToChat: "Kembali ke obrolan",
    keysLink: "Kunci API",
    keysTitle: "Kunci API Pribadi",
    createKey: "Buat kunci",
    keyNamePlaceholder: "Nama kunci (mis. CLI laptop)",
    revoke: "Cabut",
    revoked: "Dicabut",
    copyOnceHint: "Salin sekarang — kunci ini hanya ditampilkan satu kali.",
    adminLink: "Admin",
    adminTitle: "Panel Administrator",
    usersTab: "Pengguna",
    modelsTab: "Model",
    usageTab: "Pemakaian",
    addModel: "Tambah model",
    disable: "Nonaktifkan",
    enable: "Aktifkan",
    toolsTab: "Alat",
    toolCalculator: "Kalkulator (AST aman)",
    toolWebFetch: "Ambil Web (anti-SSRF)",
    toolWebSearch: "Pencarian Web (anti-SSRF)",
    welcomeGreeting: "Ada yang bisa Harness bantu?",
    welcomeSub: "Tanyakan apa saja, unggah dokumen untuk dianalisis, atau pilih model favoritmu.",
    thinkingLabel: "Proses berpikir",
    discoverModels: "Ambil daftar model",
    deleteLabel: "Hapus",
    starter1: "Ringkas poin penting dari dokumen yang kulampirkan",
    starter2: "Bantu review dan rapikan kode API FastAPI ini",
    starter3: "Susun rencana arsitektur sistem yang ringan untuk VPS kecil",
    providersTab: "Provider (Auto-Sync)",
    addAndSync: "Tambah & Sinkronkan",
    syncNow: "Sinkronkan",
    syncing: "Menyinkronkan...",
  },
  en: {
    appName: "Harness",
    tagline: "General-purpose AI assistant for chat, file reading, and tools.",
    statusReady: "System ready",
    loginTitle: "Sign in to Harness",
    signupTitle: "Create a Harness account",
    emailLabel: "Email",
    passwordLabel: "Password",
    nameLabel: "Display name",
    loginSubmit: "Sign in",
    signupSubmit: "Sign up",
    submitting: "Working...",
    noAccountPrompt: "No account yet? Sign up",
    haveAccountPrompt: "Already have an account? Sign in",
    logout: "Sign out",
    newChat: "New conversation",
    emptyChats: "No conversations yet. Start your first one.",
    loading: "Loading workspace...",
    exportData: "Export data",
    deleteAccount: "Delete account",
    confirmDelete: "Permanently delete your account and all conversations?",
    searchChats: "Search conversations...",
    noModels: "No active models",
    composerPlaceholder: "Message Harness...",
    send: "Send",
    stop: "Stop",
    regenerate: "Regenerate",
    edit: "Edit",
    save: "Save & send",
    cancel: "Cancel",
    copy: "Copy",
    copied: "Copied",
    streaming: "Waiting for model...",
    selectChatPrompt: "Select a conversation or start a new one.",
    attachFile: "Attach file",
    uploading: "Uploading...",
    detach: "Detach",
    modelSawTitle: "What the model saw",
    truncatedLabel: "Truncated",
    fullLabel: "Full",
    queuePrefix: "Queue #",
    usageLink: "Usage",
    usageTitle: "Usage & Quotas",
    dailyQuota: "Daily token quota",
    rateLimitLabel: "Rate limit",
    byModelTitle: "By model",
    recentUsageTitle: "Recent requests",
    emptyUsage: "No usage recorded yet.",
    backToChat: "Back to chat",
    keysLink: "API Keys",
    keysTitle: "Personal API Keys",
    createKey: "Create key",
    keyNamePlaceholder: "Key name (e.g. Laptop CLI)",
    revoke: "Revoke",
    revoked: "Revoked",
    copyOnceHint: "Copy now — this secret key is only shown once.",
    adminLink: "Admin",
    adminTitle: "Admin Panel",
    usersTab: "Users",
    modelsTab: "Models",
    usageTab: "Usage",
    addModel: "Add model",
    disable: "Disable",
    enable: "Enable",
    toolsTab: "Tools",
    toolCalculator: "Calculator (safe AST)",
    toolWebFetch: "Web Fetch (SSRF-safe)",
    toolWebSearch: "Web Search (SSRF-safe)",
    welcomeGreeting: "How can Harness help today?",
    welcomeSub: "Ask anything, attach files to analyze, or switch between configured models.",
    thinkingLabel: "Thinking process",
    discoverModels: "Fetch models",
    deleteLabel: "Delete",
    starter1: "Summarize the key takeaways from my attached file",
    starter2: "Review and optimize this FastAPI endpoint",
    starter3: "Design a lean deployment plan for a small CPU VPS",
    providersTab: "Providers (Auto-Sync)",
    addAndSync: "Add & Sync",
    syncNow: "Sync now",
    syncing: "Syncing...",
  },
};

export function getMessages(locale?: string | null): Messages {
  return locale === "en" ? DICTIONARY.en : DICTIONARY.id;
}
