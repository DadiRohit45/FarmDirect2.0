/**
 * FarmDirect 2.0 — Advanced AI & Grounded Hybrid RAG Engine
 * 
 * Orchestrates:
 * 1. Strict Privacy Firewall (Zero-leakage PII & injection protection)
 * 2. Contextual Query Rewriter & Multi-Tier Memory (Pronoun & follow-up resolution)
 * 3. Live Structured DataStore (Instant, reliable product catalog & pricing)
 * 4. Hybrid Dense Vector + BM25 RRF Retrieval from Capstone & Domain Docs
 * 5. Adaptive Ollama Generation with General-Knowledge Routing & Deterministic Fallback
 * 6. Self-Improving Telemetry & Diagnostics
 */

import { RAG_KNOWLEDGE_BASE } from './ragKnowledgeBase.js';
import { generateGeminiResponse, getGeminiConfig } from './geminiClient.js';
import { validateQuerySecurity, EXACT_SECURITY_REFUSAL, sanitizeContextForPrompt } from './privacyGuard.js';
import { getMemoryManager } from './memoryManager.js';
import { rewriteContextualQuery, classifyIntent, isQueryDomainRelated } from './queryRewriter.js';
import { hybridRetrieveChunks } from './hybridRAG.js';
import { AI_TOOLS } from './toolRegistry.js';
import { recordQueryTelemetry } from './evaluationTracker.js';
import { getLiveProducts, searchProducts } from './dataStore.js';

export const FORMAL_UNRELATED_ERROR_EN = 
`I apologize, but I am unable to answer this question. As the FarmDirect 2.0 AI Assistant, I can only assist with inquiries related to FarmDirect 2.0, fresh agricultural produce, farmer operations, mandi pricing, cold-chain delivery, and platform features.

Please ask a question related to FarmDirect services or explore our platform features below:
• [Open Fresh Market](#customer)
• [Farmer Harvest Portal](#farmer)
• [RWBCIS Crop Insurance Scheme](#rwbcis)
• [Live Order Tracking](#tracking)`;

export const FORMAL_UNRELATED_ERROR_TE = 
`క్షమించండి, నేను ఈ ప్రశ్నకు సమాధానం ఇవ్వలేను. ఫామ్‌డైరెక్ట్ 2.0 AI సహాయకుడిగా, నేను కేవలం ఫామ్‌డైరెక్ట్ 2.0, తాజా వ్యవసాయ ఉత్పత్తులు, ధరలు, రైతు సేవలు, శీతల రవాణా మరియు వేదిక ఫీచర్లకు సంబంధించిన ప్రశ్నలకు మాత్రమే సమాధానం ఇవ్వగలను.

దయచేసి ఫామ్‌డైరెక్ట్ కు సంబంధించిన ప్రశ్నలను అడగండి:
• [తాజా మార్కెట్](#customer)
• [రైతు పోర్టల్](#farmer)
• [RWBCIS పంట బీమా](#rwbcis)
• [లైవ్ ఆర్డర్ ట్రాకింగ్](#tracking)`;

// Domain stop words to ignore in BM25 scoring
const STOP_WORDS = new Set([
  'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for', 'from', 'has', 'he',
  'in', 'is', 'it', 'its', 'of', 'on', 'that', 'the', 'to', 'was', 'were',
  'will', 'with', 'what', 'how', 'why', 'when', 'where', 'who', 'which', 'can',
  'please', 'tell', 'me', 'about', 'explain', 'give', 'does', 'do', 'i', 'my', 'you'
]);

// Multilingual & domain synonym dictionary for backward compatibility
const SYNONYMS = {
  'insurance': ['rwbcis', 'scheme', 'bima', 'weather', 'climate', 'parametric', 'dbt', 'subsidy', 'premium'],
  'rwbcis': ['insurance', 'weather', 'bima', 'kasimkota', 'anandapuram', 'deficit', 'subsidy', 'scheme'],
  'bima': ['rwbcis', 'insurance', 'weather', 'scheme'],
  'weather': ['rwbcis', 'insurance', 'climate', 'temperature', 'rainfall', 'cyclone', 'aws', 'station'],
  'subsidy': ['rwbcis', 'premium', 'government', 'share', 'cost'],
  'tracking': ['order', 'delivery', 'reefer', 'porter', 'driver', 'status', 'transit', 'stepper', 'cold chain'],
  'track': ['tracking', 'order', 'delivery', 'reefer', 'driver', 'van', 'transit'],
  'delivery': ['tracking', 'dispatch', 'porter', 'reefer', 'van', 'arrival', 'steps'],
  'reefer': ['tracking', 'cold chain', 'temperature', 'van', 'porter', 'carrier', 'truck'],
  'temperature': ['reefer', 'cold chain', 'telemetry', 'cargo', '10.4', 'iot'],
  'driver': ['porter', 'vehicle', 'suresh maddala', 'contact', 'ap-31-tv-8821'],
  'price': ['collar', 'formula', 'mandi', 'volatility', 'floor', 'ceiling', 'p_settle', 'risk pool'],
  'pricing': ['collar', 'formula', 'mandi', 'apmc', 'volatility', 'floor', 'ceiling'],
  'collar': ['price', 'formula', 'volatility', 'bounding', '85%', '115%', 'risk pool'],
  'formula': ['collar', 'matching', 'math', 'p_settle', 'gale-shapley', 'algorithm'],
  'mandi': ['apmc', 'anandapuram', 'anakapalli', 'commission', 'spot price', 'collar'],
  'farmer': ['blind yield', 'harvest', 'e-crop', 'upi', 'escrow', 'crates', 'qr bags', 'weighbridge'],
  'harvest': ['blind yield', 'crates', 'sunrise', 'dawn', 'farmer', 'yield entry'],
  'yield': ['blind yield', 'harvest', 'quantity', 'acreage', 'farmer'],
  'upi': ['escrow', 'payout', 'settlement', 'weighbridge', 'instant', '6 seconds'],
  'payout': ['upi', 'escrow', 'settlement', 'instant', 'payment', 'money'],
  'kirana': ['hub', 'micro depot', 'mvp colony', 'seethammadhara', 'dual otp', 'pickup', 'crates'],
  'hub': ['kirana', 'micro depot', 'depot', 'cluster', 'weighbridge', 'intake'],
  'otp': ['dual otp', 'handshake', 'pickup', 'verification', 'fd-4821', 'pin'],
  'bulk': ['institutional', 'forward contract', 'hotel', 'novotel', 'canteen', '50kg', 'tier discount'],
  'customer': ['retail', 'fresh', 'pesticide', 'vegetables', 'basket', 'replacement', 'market'],
  'residue': ['pesticide', 'chemical', 'lab report', '0.00%', 'quality'],
  'admin': ['credentials', 'login', 'email', 'password', 'supabase', 'governance', 'rbac'],
  'password': ['admin', 'credentials', 'login', 'security', 'auth', 'supabase'],
  'రైతు': ['farmer', 'harvest', 'blind yield'],
  'బీమా': ['rwbcis', 'insurance', 'weather'],
  'ధర': ['price', 'collar', 'pricing'],
  'ట్రాకింగ్': ['tracking', 'delivery', 'order'],
  'ఆర్డర్': ['order', 'delivery', 'tracking'],
  'కిరాణా': ['kirana', 'hub', 'depot']
};

/**
 * Tokenize a text string into normalized root tokens
 */
export function tokenize(text) {
  if (!text) return [];
  return text
    .toLowerCase()
    .replace(/[^\w\s\u0C00-\u0C7F]/g, ' ')
    .split(/\s+/)
    .filter(token => token.length > 1 && !STOP_WORDS.has(token));
}

/**
 * Expand query tokens with domain synonyms
 */
export function expandTokens(tokens) {
  const expanded = new Set(tokens);
  for (const token of tokens) {
    if (SYNONYMS[token]) {
      for (const syn of SYNONYMS[token]) {
        expanded.add(syn);
      }
    }
  }
  return Array.from(expanded);
}

/**
 * RAG Retriever (BM25 baseline maintained for compatibility)
 */
export function retrieveRelevantChunks(query, userRole = null, topK = 3) {
  const queryTokens = tokenize(query);
  if (queryTokens.length === 0) return [];
  const searchTokens = expandTokens(queryTokens);

  const scored = RAG_KNOWLEDGE_BASE.map(chunk => {
    let score = 0;
    const titleTokens = tokenize(chunk.title);
    const keywordTokens = chunk.keywords.flatMap(kw => tokenize(kw));
    const contentTokens = tokenize(chunk.content);

    for (const token of searchTokens) {
      if (titleTokens.includes(token)) score += 5.0;
      if (keywordTokens.includes(token)) score += 3.0;
      const freq = contentTokens.filter(t => t === token).length;
      score += Math.min(freq, 4) * 1.0;
    }

    const cleanQuery = query.toLowerCase().trim();
    if (cleanQuery.length > 4 && chunk.content.toLowerCase().includes(cleanQuery)) {
      score += 8.0;
    }

    if (userRole) {
      const role = userRole.toLowerCase();
      if (role === 'farmer' && (chunk.category === 'farmer' || chunk.category === 'schemes' || chunk.category === 'pricing')) {
        score += 2.0;
      } else if (role === 'consumer' && (chunk.category === 'customer' || chunk.category === 'bulk' || chunk.category === 'logistics')) {
        score += 2.0;
      } else if (role === 'kirana' && (chunk.category === 'kirana' || chunk.category === 'logistics')) {
        score += 2.0;
      }
    }

    return { chunk, score };
  });

  return scored
    .filter(item => item.score > 1.5)
    .sort((a, b) => b.score - a.score)
    .slice(0, topK)
    .map(item => ({ ...item.chunk, relevanceScore: item.score }));
}

/**
 * Detects whether the user explicitly asks for a link, URL, portal, page, or navigation
 */
export function userAskedForLink(query) {
  if (!query || typeof query !== 'string') return false;
  const q = query.toLowerCase().trim();

  // 1. Explicit link request words
  if (/\b(link|links|url|urls|website|portal|webpage)\b/i.test(q)) {
    return true;
  }

  // 2. Direct navigation commands
  if (/\b(take\s+me\s+to|direct\s+me\s+to|navigate\s+to|go\s+to|redirect\s+to)\b/i.test(q)) {
    return true;
  }

  // 3. Opening or accessing a page or feature
  if (
    /^(open|launch|visit)\s+(the\s+)?(market|portal|dashboard|page|store|tracker|tracking|desk|hub|app|customer|farmer|kirana|bulk|rwbcis|login|register)/i.test(q) ||
    /\b(how\s+(can\s+i|do\s+i|to)\s+(open|access|visit|go\s+to))\b/i.test(q) ||
    /\b(where\s+(can\s+i|do\s+i|to)\s+(open|access|visit|find\s+the\s+link))\b/i.test(q) ||
    /\b(show|give|share|send|provide)\s+(me\s+)?(the\s+)?(link|url|portal|page|website)\b/i.test(q)
  ) {
    return true;
  }

  // 4. Telugu navigation terms
  if (/\b(లింక్|పోర్టల్|వెబ్‌సైట్|ఓపెన్\s+చేయి)\b/i.test(q)) {
    return true;
  }

  return false;
}

/**
 * Strips markdown links and buttons, returning a pure text message
 */
export function stripMarkdownLinks(text) {
  if (!text) return '';

  // Remove standalone link lines and bulleted link lines
  let cleaned = text
    .split('\n')
    .filter(line => {
      const trimmed = line.trim();
      if (/^(\s*[-•*]?\s*)?\[[^\]]+\]\(#?[a-zA-Z0-9_\-\/:]+\)(\s*[•·,\-]?\s*)*$/i.test(trimmed)) {
        return false;
      }
      if (/^(Quick Links|Features|Explore Features|ఫీచర్లు):?$/i.test(trimmed)) {
        return false;
      }
      return true;
    })
    .join('\n');

  // Convert inline links like "[Fresh Market](#customer)" to plain "Fresh Market"
  cleaned = cleaned.replace(/\[([^\]]+)\]\(#?[a-zA-Z0-9_\-\/:]+\)/g, '$1');

  // Clean excessive blank lines
  return cleaned.replace(/\n{3,}/g, '\n\n').trim();
}

/**
 * Ensures feature links are provided ONLY if the user asked for a link.
 * If the user did not ask for a link, strips all links and returns a clean text message.
 */
export function ensureFeatureLink(text, query = '', retrievedChunks = []) {
  if (!text) return '';

  // RULE: Give links ONLY when user asks for them. If not asked for a link, return pure text message.
  if (!userAskedForLink(query)) {
    return stripMarkdownLinks(text);
  }

  // If text already includes a markdown link to a hash or url, return as is
  if (/\[[^\]]+\]\(#?[a-zA-Z0-9_\-\/:]+\)/.test(text)) {
    return text;
  }

  const qLower = (query || '').toLowerCase();

  // 1. Match specific feature keywords in user prompt
  if (qLower.includes('rwbcis') || qLower.includes('insurance') || qLower.includes('bima') || qLower.includes('crop protection') || qLower.includes('weather scheme')) {
    return `${text}\n\n[RWBCIS Crop Insurance Scheme](#rwbcis)`;
  }
  if (qLower.includes('track') || qLower.includes('reefer') || qLower.includes('delivery') || qLower.includes('deliver') || qLower.includes('driver') || qLower.includes('transit') || qLower.includes('cold chain') || qLower.includes('where is my order')) {
    return `${text}\n\n[Live Order Tracking](#tracking)`;
  }
  if (qLower.includes('farmer') || qLower.includes('sell') || qLower.includes('harvest') || qLower.includes('yield') || qLower.includes('upi') || qLower.includes('escrow') || qLower.includes('payout') || qLower.includes('weighbridge')) {
    return `${text}\n\n[Farmer Harvest Portal](#farmer)`;
  }
  if (qLower.includes('kirana') || qLower.includes('hub') || qLower.includes('depot') || qLower.includes('dual otp') || qLower.includes('otp') || qLower.includes('pickup')) {
    return `${text}\n\n[Kirana Hub Portal](#kirana)`;
  }
  if (qLower.includes('bulk') || qLower.includes('wholesale') || qLower.includes('institution') || qLower.includes('50kg') || qLower.includes('hotel') || qLower.includes('canteen')) {
    return `${text}\n\n[Bulk Procurement Desk](#bulk)`;
  }
  if (qLower.includes('collar') || qLower.includes('p_settle') || qLower.includes('floor') || qLower.includes('ceiling') || qLower.includes('15%') || qLower.includes('price protect')) {
    return `${text}\n\n[Price Collar Analysis](#farmer)`;
  }
  if (qLower.includes('buy') || qLower.includes('order') || qLower.includes('price') || qLower.includes('vegetable') || qLower.includes('veggie') || qLower.includes('tomato') || qLower.includes('market') || qLower.includes('cart') || qLower.includes('fresh')) {
    return `${text}\n\n[Open Fresh Market](#customer)`;
  }
  if (qLower.includes('login') || qLower.includes('sign in') || qLower.includes('register') || qLower.includes('account') || qLower.includes('signup')) {
    return `${text}\n\n[Sign In / Register](#login)`;
  }

  // 2. Fallback based on retrieved knowledge chunks
  if (retrievedChunks && retrievedChunks.length > 0) {
    const primary = retrievedChunks[0];
    if (primary.action) {
      return `${text}\n\n[${primary.action.label.replace(/^👉\s*/, '').replace(/[\u{1F300}-\u{1F9FF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]/gu, '').trim()}](${primary.action.hash})`;
    }
    const cat = primary.category;
    if (cat === 'schemes') return `${text}\n\n[RWBCIS Crop Insurance Scheme](#rwbcis)`;
    if (cat === 'logistics') return `${text}\n\n[Live Order Tracking](#tracking)`;
    if (cat === 'farmer') return `${text}\n\n[Farmer Harvest Portal](#farmer)`;
    if (cat === 'pricing') return `${text}\n\n[Price Collar Analysis](#farmer)`;
    if (cat === 'kirana') return `${text}\n\n[Kirana Hub Portal](#kirana)`;
    if (cat === 'bulk') return `${text}\n\n[Bulk Procurement Desk](#bulk)`;
    if (cat === 'customer' || cat === 'products') return `${text}\n\n[Open Fresh Market](#customer)`;
  }

  // 3. General overview / what is FarmDirect
  if (qLower.includes('farmdirect') || qLower.includes('overview') || qLower.includes('platform') || qLower.includes('app') || qLower.includes('what is')) {
    return `${text}\n\n[FarmDirect Overview](#home) • [Open Fresh Market](#customer)`;
  }

  return `${text}\n\n[Open Fresh Market](#customer) • [Farmer Harvest Portal](#farmer)`;
}

/**
 * Grounded Local RAG Synthesizer (Factual fallback when Gemini is offline or unconfigured)
 */
export function synthesizeLocalRAGResponse(query, retrievedChunks = [], userRole = null, isTelugu = false, intent = null) {
  const q = (query || '').trim();
  const qLower = q.toLowerCase();

  // 1. Greetings & Pleasantries
  if (/^(hi|hello|hey|namaste|namaskaram|vanakkam|good\s+(morning|afternoon|evening|day)|greetings|yo)\b/i.test(qLower) || qLower === 'hi' || qLower === 'hello') {
    return {
      text: isTelugu
        ? `నమస్కారం! నేను స్ప్రౌట్ (Sprout), ఫామ్‌డైరెక్ట్ 2.0 AI నాలెడ్జ్ అసిస్టెంట్. నేను మీకు ఎలా సహాయపడగలను?`
        : `Hello! I'm Sprout, your FarmDirect 2.0 AI knowledge assistant. How can I help you today?`,
      sources: [],
      actions: []
    };
  }

  // 2. Identity & Capability
  if (qLower.includes('who are you') || qLower.includes('what is your name') || qLower.includes('what can you do') || qLower === 'help') {
    return {
      text: isTelugu
        ? `నేను **స్ప్రౌట్ (Sprout)**, ఫామ్‌డైరెక్ట్ 2.0 అధికారిక AI అసిస్టెంట్. నేను తాజా పంట ధరలు, ఆర్డర్లు, ±15% ప్రైస్ కాలర్, RWBCIS పంట బీమా మరియు శీతల రవాణా సమాచారాన్ని అందించగలను.`
        : `I am **Sprout**, the official AI Knowledge Assistant for FarmDirect 2.0. I provide real-time information on fresh harvest pricing, order logistics, the ±15% Price Collar, RWBCIS weather insurance, and cold-chain deliveries.`,
      sources: [],
      actions: []
    };
  }

  // 3. Live Product Catalog match from dataStore
  const matchedProducts = searchProducts(q);
  if (matchedProducts.length > 0) {
    const p = matchedProducts[0];
    const savings = Math.round(((p.marketPricePerKg - p.pricePerKg) / p.marketPricePerKg) * 100);
    return {
      text: isTelugu
        ? `**${p.name}**\n- ధర: ₹${p.pricePerKg}/${p.unit} (మండీ మార్కెట్ ధర: ₹${p.marketPricePerKg}, ఆదా: ${savings}%)\n- రైతు: ${p.farmerName} (${p.village})\n- ల్యాబ్ పరీక్ష: ${p.chemicalResidue}\n- నిల్వ: ${p.stockKg} kg తాజా నిల్వ ఉంది.`
        : `**${p.name}**\n- **Price:** ₹${p.pricePerKg}/${p.unit} (APMC Mandi Price: ₹${p.marketPricePerKg}, Savings: ${savings}%)\n- **Farmer:** ${p.farmerName} from ${p.village}\n- **Lab Certified:** ${p.chemicalResidue}\n- **Available Stock:** ${p.stockKg} kg dawn-harvested.`,
      sources: [{ title: `Product: ${p.name}`, category: 'products' }],
      actions: [{ label: 'View in Market', hash: '#customer', view: 'customer' }]
    };
  }

  // 4. Synthesize directly from Top Matched RAG Knowledge Base Chunks
  if (retrievedChunks && retrievedChunks.length > 0) {
    const primary = retrievedChunks[0];
    const text = primary.summary || primary.content;
    const actions = primary.action ? [primary.action] : [];
    return {
      text: `### ${primary.title}\n\n${text}`,
      sources: retrievedChunks.map(c => ({ title: c.title, category: c.category })),
      actions
    };
  }

  // 5. Default notice when Gemini API key is missing
  return {
    text: isTelugu
      ? `గమనిక: పూర్తి స్థాయి AI విశ్లేషణ కోసం Google Gemini API కీ అవసరం. దయచేసి \`backend/.env\` లో \`GEMINI_API_KEY\` ని కాన్ఫిగర్ చేయండి లేదా పైన ఉన్న ⚙️ సెట్టింగ్స్ లో కీని నమోదు చేయండి.`
      : `### 🌾 FarmDirect 2.0 Knowledge Base\n\nFarmDirect 2.0 is an algorithmic agricultural supply chain connecting farmers directly to consumers and Kirana hubs across the Anakapalli–Pendurthi–Visakhapatnam corridor.\n\n> 💡 **Tip:** To enable real-time generative Q&A across any question, configure your **Google Gemini API Key** in \`backend/.env\` (\`GEMINI_API_KEY\`) or click the ⚙️ Settings icon in the header.`,
    sources: [],
    actions: [
      { label: 'Fresh Market', hash: '#customer', view: 'customer' },
      { label: 'Farmer Desk', hash: '#farmer', view: 'farmer' }
    ]
  };
}

/**
 * Main RAG & Intelligence Assistant Processor
 * Strictly uses Verified Grounding Context + Google Gemini 1.5 Flash
 */
export async function queryRAGAssistant(query, userRole = null, isTelugu = false, options = {}) {
  const startTime = Date.now();
  const currentUser = options.currentUser || null;

  // 1. STRICT PRIVACY & INJECTION FIREWALL
  const securityCheck = validateQuerySecurity(query, currentUser);
  if (!securityCheck.isPermitted) {
    recordQueryTelemetry({
      query,
      rewrittenQuery: query,
      intent: { type: 'SECURITY_BLOCKED' },
      retrievedDocIds: [],
      relevanceScore: 0,
      latencyMs: Date.now() - startTime,
      engine: 'Privacy-Firewall',
      isSuccessful: false
    });

    return {
      text: securityCheck.refusalMessage || EXACT_SECURITY_REFUSAL,
      sources: [],
      actions: [],
      engine: 'Privacy-Firewall'
    };
  }

  // 2. CONTEXTUAL REWRITING & MEMORY
  const memory = getMemoryManager(currentUser?.id, userRole);
  const rewrittenQuery = rewriteContextualQuery(query, memory.sessionContext);
  const intent = classifyIntent(rewrittenQuery, memory.sessionContext);
  const isTeluguQuery = isTelugu || /[\u0C00-\u0C7F]/.test(query);

  // Add user turn to conversation history
  memory.addTurn('user', query, { intent: intent.type });

  // 3. FAST-PATH: INSTANT GREETINGS
  if (intent.type === 'GREETING' || /^(hi|hello|hey|namaste|namaskaram|vanakkam|good\s+(morning|afternoon|evening))\b/i.test(rewrittenQuery.trim())) {
    const greetingText = isTeluguQuery
      ? `నమస్కారం! నేను స్ప్రౌట్ (Sprout), ఫామ్‌డైరెక్ట్ 2.0 AI నాలెడ్జ్ అసిస్టెంట్. తాజా పంట ధరలు, ఆర్డర్లు, లేదా సేవల గురించి మీరు ఏమైనా అడగవచ్చు!`
      : `Hello! I'm Sprout, your FarmDirect 2.0 AI knowledge assistant. Ask me anything about fresh produce, pricing, farmer payouts, crop insurance, or delivery tracking!`;

    memory.addTurn('assistant', greetingText);
    return {
      text: greetingText,
      sources: [],
      actions: [],
      engine: 'Sprout-Greeting'
    };
  }

  // 4. RETRIEVAL LAYER: HYBRID DENSE + BM25 RAG CHUNKS + LIVE INVENTORY
  const retrievedChunks = hybridRetrieveChunks(rewrittenQuery, { userRole, topK: 4 });
  let liveProducts = [];
  try {
    const fetched = await getLiveProducts();
    liveProducts = Array.isArray(fetched) ? fetched : [];
  } catch (_) {
    liveProducts = [];
  }
  const matchingProducts = searchProducts(rewrittenQuery, liveProducts.length > 0 ? liveProducts : undefined);

  // Build Grounded Context Document
  const knowledgeContext = retrievedChunks.length > 0
    ? retrievedChunks.map((c, i) => `[Source ${i + 1}: ${c.title}]\n${c.content}`).join('\n\n')
    : `FarmDirect 2.0 is an algorithmic agricultural supply chain connecting Anakapalli and Pendurthi farmers directly to Visakhapatnam households and institutional kitchens. Core features: ±15% Algorithmic Price Collar (P_settle = max(0.85*P0, min(1.15*P0, P_mandi))), Restructured Weather Based Crop Insurance Scheme (RWBCIS with 1.5% farmer share), active solar-assisted cold-chain reefers (8-12°C), and zero-trust neighborhood Kirana micro-depots with 4-digit Dual-OTP pickup.`;

  const inventoryContext = matchingProducts.length > 0
    ? `\n\n=== MATCHING LIVE HARVEST INVENTORY ===\n` + matchingProducts.map(p => `- ${p.name}: ₹${p.pricePerKg}/${p.unit} (Market: ₹${p.marketPricePerKg}), Farmer: ${p.farmerName} from ${p.village}, Lab Certified: ${p.chemicalResidue}, Stock: ${p.stockKg} kg`).join('\n')
    : `\n\n=== SAMPLE HARVEST CATALOG ===\n` + liveProducts.slice(0, 5).map(p => `- ${p.name}: ₹${p.pricePerKg}/${p.unit} (Market: ₹${p.marketPricePerKg}), Farmer: ${p.farmerName}`).join('\n');

  const fullGroundedContext = sanitizeContextForPrompt(knowledgeContext + inventoryContext);

  // 5. SYSTEM PROMPT FOR GOOGLE GEMINI 1.5 FLASH
  const systemPrompt = `You are "Sprout", the official AI Knowledge & Operations Assistant for FarmDirect 2.0.

MISSION & TONE:
You assist smallholder farmers, retail consumers, Kirana store merchants, and institutional kitchen buyers across the Anakapalli–Pendurthi–Visakhapatnam agricultural corridor in Andhra Pradesh.
Provide clear, direct, and factually grounded answers.

GROUNDING & TRUTHFULNESS DIRECTIVES:
1. Base your answer strictly on the verified FarmDirect knowledge base and live harvest inventory provided below.
2. Answer the user's latest question directly and specifically:
   - If the user asks about Kirana depots or merchants (e.g., "what does kirana depot users do"), focus strictly on Kirana Micro-Depots (neighborhood 800m walk nodes, Dual-OTP pickup handshake, crate return deposits, holding bay intake, handling commission). Do NOT explain what farmers or other roles do unless explicitly asked.
   - If the user asks about farmers, focus strictly on farmers (dawn harvesting, blind yield logging, AP e-Crop verification, direct UPI settlement).
   - If the user asks about consumers, focus strictly on consumers (fresh crate delivery, order tracking, ±15% price collar savings).
3. For produce and price questions, cite exact figures from the context (e.g. ₹28/kg, farmer name, village, 0.00% chemical residue).
4. For operational questions (e.g., ±15% price collar, RWBCIS 1.5% insurance, 8-12°C solar reefers, Kirana micro-depot dual-OTP), explain the mechanics accurately from the context.
5. For general agricultural inquiries (farming practices, organic soil, pests, nutrition), answer helpfully and connect to FarmDirect's zero-pesticide, dawn-harvest standards.
6. If the user asks for links, include clean markdown links:
   - Fresh Market: [Open Fresh Market](#customer)
   - Farmer Desk: [Farmer Harvest Portal](#farmer)
   - RWBCIS Insurance: [RWBCIS Crop Insurance Scheme](#rwbcis)
   - Order Tracking: [Live Order Tracking](#tracking)
   - Kirana Depot: [Kirana Hub Portal](#kirana)
   - Bulk Orders: [Bulk Procurement Desk](#bulk)
7. Language: ${isTeluguQuery ? 'Respond in natural Telugu with clear formatting.' : 'Respond in clear English with clear formatting.'}
8. Never hallucinate fake prices or policies. If something is unknown, state it honestly.

VERIFIED CONTEXT:
${fullGroundedContext}`;

  // 6. DISPATCH TO GOOGLE GEMINI (via Backend Proxy or Direct Key)
  try {
    const geminiResult = await generateGeminiResponse({
      prompt: rewrittenQuery,
      messages: memory.getConversationMessages(4),
      systemPrompt: systemPrompt
    });

    if (geminiResult && geminiResult.text) {
      const linkedText = ensureFeatureLink(geminiResult.text, rewrittenQuery, retrievedChunks);
      memory.addTurn('assistant', linkedText);

      recordQueryTelemetry({
        query,
        rewrittenQuery,
        intent,
        retrievedDocIds: retrievedChunks.map(c => c.id),
        relevanceScore: retrievedChunks[0]?.fusedScore || 0.95,
        latencyMs: Date.now() - startTime,
        engine: `Gemini (${geminiResult.model})`
      });

      return {
        text: linkedText,
        sources: retrievedChunks.map(c => ({ title: c.title, category: c.category })),
        actions: userAskedForLink(query) ? (retrievedChunks[0]?.action ? [retrievedChunks[0].action] : []) : [],
        engine: `Gemini (${geminiResult.model})`
      };
    }
  } catch (geminiErr) {
    console.warn('Gemini proxy error:', geminiErr);
  }

  // 7. DETERMINISTIC LOCAL FALLBACK (When Gemini API key is missing or offline)
  const localResult = synthesizeLocalRAGResponse(rewrittenQuery, retrievedChunks, userRole, isTeluguQuery, intent);
  const linkedLocalText = ensureFeatureLink(localResult.text, rewrittenQuery, retrievedChunks);
  memory.addTurn('assistant', linkedLocalText);

  recordQueryTelemetry({
    query,
    rewrittenQuery,
    intent,
    retrievedDocIds: retrievedChunks.map(c => c.id),
    relevanceScore: retrievedChunks[0]?.fusedScore || 0.8,
    latencyMs: Date.now() - startTime,
    engine: 'RAG-Local-Fallback'
  });

  return {
    ...localResult,
    text: linkedLocalText,
    actions: userAskedForLink(query) ? (localResult.actions || []) : [],
    engine: 'RAG-Local-Fallback'
  };
}
