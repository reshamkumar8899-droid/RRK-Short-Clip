import { useCallback, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  Check,
  Download,
  FileVideo,
  Globe,
  Languages,
  Layers,
  Link2,
  Scissors,
  Shield,
  Sparkles,
  Subtitles,
  Type,
  Upload,
  Zap,
} from "lucide-react";

import { BRAND } from "../brand";
import "../landing.css";

import Silk from "../components/reactbits/Silk";
import Beams from "../components/reactbits/Beams";
import GradientText from "../components/reactbits/GradientText";
import ShinyText from "../components/reactbits/ShinyText";
import SplitText from "../components/reactbits/SplitText";
import StarBorder from "../components/reactbits/StarBorder";
import SpotlightCard from "../components/reactbits/SpotlightCard";
import TiltedCard from "../components/reactbits/TiltedCard";
import LogoLoop from "../components/reactbits/LogoLoop";
import GlareHover from "../components/reactbits/GlareHover";

/* ------------------------------------------------------------------ content */

const NAV = [
  { label: "features", href: "#features" },
  { label: "showcase", href: "#showcase" },
  { label: "how it works", href: "#how" },
  { label: "pricing", href: "#pricing" },
];

const STATS: { to: string; label: string }[] = [
  { to: "3–15", label: "clips per video" },
  { to: "9:16", label: "auto reframe" },
  { to: "30+", label: "dubbing languages" },
  { to: "<60s", label: "to first clip" },
];

const FEATURES = [
  {
    icon: Sparkles,
    title: "viral moment detection",
    body: "The model reads the transcript and scene cuts, scores every moment and keeps the 3 to 15 strongest clips. No scrubbing.",
  },
  {
    icon: Scissors,
    title: "smart vertical cropping",
    body: "Face tracking keeps the speaker centered when a 16:9 source becomes a 9:16 short. Two speakers and screencasts handled too.",
  },
  {
    icon: Subtitles,
    title: "word-level captions",
    body: "Captions transcribed word by word, styled and burned in. Swap the style of any clip in one click.",
  },
  {
    icon: Type,
    title: "hooks that stop the scroll",
    body: "Every clip opens with a hook written from what is said in it. Rewrite, restyle or move it before you post.",
  },
  {
    icon: Languages,
    title: "dub into 30+ languages",
    body: "Keep the speaker's own voice while the clip is dubbed, then re-transcribe so captions land in the target language.",
  },
  {
    icon: Globe,
    title: "export & publish",
    body: "Download ready-to-post files or push straight to TikTok, Instagram Reels and YouTube Shorts.",
  },
  {
    icon: Upload,
    title: "any long video",
    body: "Paste a YouTube link or upload a podcast, stream, webinar or interview at full resolution.",
  },
  {
    icon: Zap,
    title: "effects on autopilot",
    body: "Color grading, transitions and visual touches generated for each clip instead of applied by hand.",
  },
  {
    icon: Shield,
    title: "private by design",
    body: "Run the whole pipeline yourself and your source footage never leaves your infrastructure.",
  },
];

const STEPS = [
  { no: "01", title: "drop a long video", body: "Paste a link or upload. Podcasts, streams, interviews and webinars all work." },
  { no: "02", title: "the ai finds moments", body: "Every moment is scored, then the standalone ones are cut automatically." },
  { no: "03", title: "reframe & caption", body: "Vertical 9:16 with face tracking, hooks and word-level captions." },
  { no: "04", title: "post everywhere", body: "Download the files, or publish straight to Shorts, Reels and TikTok." },
];

const SOURCES = [
  { icon: FileVideo, name: "youtube" },
  { icon: Globe, name: "instagram" },
  { icon: Layers, name: "podcasts" },
];

/* ------------------------------------------------------------------ helpers */

const MarqueeItem = ({ text }: { text: string }) => (
  <span
    className="font-mono uppercase"
    style={{
      fontSize: 11,
      letterSpacing: "0.18em",
      color: "var(--color-muted)",
      display: "inline-flex",
      alignItems: "center",
      gap: 18,
      padding: "0 14px",
      whiteSpace: "nowrap",
    }}
  >
    {text}
    <i
      aria-hidden="true"
      style={{
        width: 4,
        height: 4,
        borderRadius: 999,
        background: "oklch(76% 0.17 50)",
        opacity: 0.8,
      }}
    />
  </span>
);

/* -------------------------------------------------------------------- page */

export default function LandingPage() {
  const navigate = useNavigate();
  const [heroUrl, setHeroUrl] = useState("");

  const openStudioWithUrl = useCallback(
    (raw: string) => {
      const value = raw.trim();
      if (value) {
        try {
          localStorage.setItem("rrk_pending_url", value);
        } catch {
          /* storage can be blocked; the studio still opens */
        }
      }
      navigate("/studio");
    },
    [navigate]
  );

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    openStudioWithUrl(heroUrl);
  };

  return (
    <div className="land">
      <div className="land-grain" aria-hidden="true" />

      {/* ------------------------------------------------------------- nav */}
      <header className="land-nav">
        <Link to="/" className="flex items-center gap-2.5">
          <span
            className="grid h-8 w-8 place-items-center rounded-full"
            style={{
              background: "color-mix(in oklab, oklch(76% 0.17 50) 16%, transparent)",
              border: "1px solid color-mix(in oklab, oklch(76% 0.17 50) 28%, transparent)",
            }}
          >
            <Scissors size={14} style={{ color: "oklch(76% 0.17 50)" }} />
          </span>
          <span className="font-display text-xl lowercase text-ink tracking-tight">
            {BRAND.name}
          </span>
        </Link>

        <nav className="land-nav-links">
          {NAV.map((item) => (
            <a key={item.href} href={item.href}>
              {item.label}
            </a>
          ))}
          <Link to="/studio">clip studio</Link>
        </nav>

        <div className="flex items-center gap-2">
          <Link
            to="/login"
            className="hidden sm:inline-flex text-sm lowercase text-muted hover:text-ink transition-colors px-2"
          >
            sign in
          </Link>
          <StarBorder
            as={Link}
            to="/studio"
            color="oklch(76% 0.17 50)"
            trailColor="oklch(76% 0.17 50)"
            backgroundColor="oklch(76% 0.17 50)"
            textColor="oklch(17% 0.03 50)"
            borderColor="oklch(84% 0.14 62)"
            radius={999}
            thickness={1}
            duration={5}
            glow={0.5}
            hover="lap"
            className="!py-2.5 !px-5 !text-[13px] !font-semibold !normal-case"
          >
            <span className="inline-flex items-center gap-1.5">
              launch app <ArrowRight size={14} />
            </span>
          </StarBorder>
        </div>
      </header>

      {/* ------------------------------------------------------------- hero */}
      <section className="land-hero">
        <div className="land-hero-silk" aria-hidden="true">
          <Silk
            speed={2.2}
            scale={3.4}
            color="#080a18"
            sheenColor="#9fc0ff"
            noiseIntensity={0.25}
            rotation={0.7}
            sheen={0.85}
            depth={0.6}
            glow={0.12}
            wave={0.45}
            ripple={0.3}
            interactionStrength={0.4}
            intro
            fade={0.55}
          />
        </div>

        <div className="land-hero-beams" aria-hidden="true">
          <Beams
            color="#ffc081"
            beamWidth={26}
            rotation={34}
            speed={0.42}
            waveLength={190}
            depth={0.55}
            sharpness={0.92}
            glow={0.55}
            brightness={1.7}
            grain={0.08}
            quality={0.85}
            mouseInteraction
            mouseStrength={0.5}
          />
        </div>

        <div className="land-hero-vignette" aria-hidden="true" />
        <div className="land-hero-aflare" aria-hidden="true" />

        <div className="land-wrap">
          <div className="land-hero-grid">
            <div>
              <p className="land-kicker">
                <i aria-hidden="true" />
                ai clip maker · {BRAND.full}
              </p>

              <h1 className="land-h1">
                <span className="line">long video in,</span>
                <span className="line">
                  <GradientText
                    colors={["oklch(68% 0.19 20)", "oklch(79% 0.16 42)", "oklch(66% 0.17 16)"]}
                    animationSpeed={9}
                    variant="linear"
                    angle={100}
                    className="verb"
                  >
                    viral shorts
                  </GradientText>{" "}
                  out.
                </span>
              </h1>

              <p className="land-lede">
                paste a video link or upload a podcast, stream or interview. the ai picks the{" "}
                <b>3 to 15 moments</b> worth posting, reframes them to 9:16 around the people
                talking, and burns in the captions. ready for tiktok, reels and shorts in minutes.
              </p>

              <form className="land-form" onSubmit={handleSubmit}>
                <label className="land-field">
                  <Link2 size={16} aria-hidden="true" />
                  <input
                    type="text"
                    value={heroUrl}
                    onChange={(event) => setHeroUrl(event.target.value)}
                    placeholder="paste a video link"
                    aria-label="Video link"
                  />
                </label>
                <button type="submit" className="land-cta">
                  get free clips <ArrowRight size={15} />
                </button>
                <Link to="/studio" className="land-ghost">
                  <Upload size={15} /> upload a file
                </Link>
              </form>

              <div className="land-meta-row">
                <span className="land-pill">
                  <Check size={11} /> no credit card
                </span>
                <span className="lowercase">first video free · then 20 min every month</span>
              </div>

              <div className="land-sources">
                <span className="lowercase" style={{ color: "var(--color-muted)" }}>
                  clip a link from
                </span>
                {SOURCES.map(({ icon: Icon, name }, index) => (
                  <span key={name} className="lowercase">
                    {index > 0 && (
                      <span aria-hidden="true" style={{ color: "var(--color-muted)" }}>
                        ·
                      </span>
                    )}
                    <Icon size={13} /> {name}
                  </span>
                ))}
              </div>
            </div>

            {/* art */}
            <div className="land-art">
              <div className="land-art-stage">
                <TiltedCard
                  containerHeight="100%"
                  containerWidth="100%"
                  imageHeight="100%"
                  imageWidth="100%"
                  rotateAmplitude={11}
                  scaleOnHover={1.04}
                  showTooltip={false}
                  captionText=""
                  radius={26}
                  glare={0.35}
                  floating
                >
                  <div className="land-art-phone">
                    <img
                      src="/screens/split-vertical.webp"
                      alt="A vertical 9:16 clip reframed from a two-speaker podcast"
                    />
                  </div>
                </TiltedCard>
              </div>

              <div className="land-art-stats">
                <span>
                  <b>9:16</b>reframe
                </span>
                <span>
                  <b>auto</b>captions
                </span>
                <span>
                  <b>hook</b>written
                </span>
              </div>

              <span className="land-art-tag">
                <b>rrk</b> · generated in the studio
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* ---------------------------------------------------------- marquee */}
      <div className="land-marquee">
        <LogoLoop
          ariaLabel="Built for every video platform"
          logos={[
            "youtube shorts",
            "instagram reels",
            "tiktok",
            "podcasts",
            "streams",
            "interviews",
            "webinars",
            "courses",
            "keynotes",
            "live vods",
          ].map((text) => ({ node: <MarqueeItem text={text} />, title: text }))}
          speed={58}
          logoHeight={18}
          gap={10}
          fadeOut
          fadeOutColor="#05040a"
          pauseOnHover
          scaleOnHover
        />
      </div>

      {/* ------------------------------------------------------------ stats */}
      <section className="land-stats">
        <div className="land-wrap">
          <div className="land-stats-grid">
            {STATS.map((stat) => (
              <div className="land-stat" key={stat.label}>
                <div className="land-stat-n">{stat.to}</div>
                <div className="land-stat-l">{stat.label}</div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* --------------------------------------------------------- features */}
      <section id="features" className="land-section">
        <div className="land-wrap">
          <p className="land-eyebrow">01 · features</p>
          <h2 className="land-h2">
            <ShinyText
              text="ai clipping that finds the moments worth posting"
              color="#d9d4e4"
              shineColor="#f6d3a8"
              speed={3}
              shineWidth={26}
              className="font-display"
            />
          </h2>
          <p className="land-sub">
            Screens from the app and clips it made. Everything a long video needs to become a
            week of shorts.
          </p>

          <div className="land-features">
            {FEATURES.map((feature, index) => {
              const Icon = feature.icon;
              return (
                <SpotlightCard
                  key={feature.title}
                  className="land-feature !p-0 !rounded-[20px] !bg-transparent !shadow-none"
                  spotlightColor="oklch(80% 0.16 50)"
                  intensity={0.13}
                  spotlightSize={260}
                  borderGlow={0.7}
                  grain={0.04}
                >
                  <div style={{ padding: "26px 24px 28px" }}>
                    <span className="land-feature-no">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="land-feature-ico">
                      <Icon size={19} />
                    </span>
                    <h3>{feature.title}</h3>
                    <p>{feature.body}</p>
                  </div>
                </SpotlightCard>
              );
            })}
          </div>
        </div>
      </section>

      {/* --------------------------------------------------------- showcase */}
      <section id="showcase" className="land-section" style={{ borderTop: "1px solid var(--color-rule)" }}>
        <div className="land-wrap">
          <p className="land-eyebrow">02 · one video, many clips</p>
          <h2 className="land-h2">one long episode in. ready-to-post clips out.</h2>
          <p className="land-sub">
            No prompts, no settings and no scrubbing: the ai scored every moment, kept the ones
            that stand on their own and cut them with captions and a hook.
          </p>

          <div className="land-showcase">
            <figure style={{ margin: 0 }}>
              <div className="land-frame land-frame-169">
                <img src="/screens/ep-source.webp" alt="The original 16:9 podcast episode" />
                <span className="land-frame-window" aria-hidden="true" />
                <span className="land-frame-stamp">26:54</span>
              </div>
              <figcaption className="land-frame-cap">the full episode · 16:9</figcaption>
            </figure>

            <div className="land-arrow" aria-hidden="true">
              <span className="land-arrow-line" />
              auto
            </div>

            <figure style={{ margin: 0 }}>
              <div className="land-frame land-frame-916">
                <img src="/screens/split-vertical.webp" alt="The same moment reframed to a 9:16 clip" />
                <span className="land-frame-stamp">0:44</span>
              </div>
              <figcaption className="land-frame-cap">the clip · 9:16</figcaption>
            </figure>
          </div>

          <div className="land-show-notes">
            <div className="land-note">
              <div className="land-note-k">viral score · 88/100</div>
              <div className="land-note-v lowercase">
                “i knew i was marrying her on our third date”
              </div>
            </div>
            <div className="land-note">
              <div className="land-note-k">framing · two-shot → stacked</div>
              <div className="land-note-v lowercase">
                both speakers kept in frame, no manual crop
              </div>
            </div>
            <div className="land-note">
              <div className="land-note-k">captions · word-level</div>
              <div className="land-note-v lowercase">
                burned in, styled, ready to post
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* --------------------------------------------------------------- how */}
      <section id="how" className="land-section" style={{ borderTop: "1px solid var(--color-rule)" }}>
        <div className="land-wrap">
          <p className="land-eyebrow">03 · workflow</p>
          <h2 className="land-h2">
            <SplitText
              text="three steps to your next viral clip"
              tag="span"
              splitType="words"
              effect="rise"
              delay={55}
              duration={0.9}
              textAlign="left"
              className="font-display"
            />
          </h2>
          <p className="land-sub">
            From raw footage to finished shorts — clipping, captions and formatting in one
            pipeline.
          </p>

          <div className="land-steps">
            {STEPS.map((step) => (
              <div className="land-step" key={step.no}>
                <span className="land-step-no">{step.no}</span>
                <h3>{step.title}</h3>
                <p>{step.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* --------------------------------------------------------------- cta */}
      <section id="pricing" className="land-cta-band">
        <div className="land-wrap">
          <div className="land-cta-card">
            <div className="land-cta-blur" aria-hidden="true">
              <Silk
                speed={2}
                scale={1.8}
                color="#130c22"
                sheenColor="#ffb066"
                noiseIntensity={0.8}
                sheen={0.6}
                depth={0.45}
                glow={0.35}
                wave={0.6}
                ripple={0.5}
                mouseInteraction={false}
                intro={false}
                fade={0.55}
              />
            </div>

            <div className="land-cta-inner">
              <p className="land-eyebrow" style={{ justifyContent: "center" }}>
                04 · start
              </p>
              <h2
                className="font-display"
                style={{
                  fontSize: "clamp(2rem, 4vw, 3.2rem)",
                  lineHeight: 1.02,
                  letterSpacing: "-0.03em",
                  textTransform: "lowercase",
                  color: "var(--color-ink)",
                  marginBottom: 14,
                }}
              >
                ready to clip your first video?
              </h2>
              <p
                className="lowercase"
                style={{
                  color: "var(--color-muted)",
                  maxWidth: "44ch",
                  margin: "0 auto",
                  lineHeight: 1.65,
                }}
              >
                sign in to {BRAND.name} and turn your back catalogue into a stream of shorts.
              </p>

              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  justifyContent: "center",
                  gap: 12,
                  marginTop: 28,
                }}
              >
                <GlareHover
                  borderRadius="999px"
                  glareColor="#ffffff"
                  glareOpacity={0.35}
                  glareAngle={-25}
                  glareSize={260}
                  transitionDuration={720}
                  className="!border-0 !p-0"
                  style={{ width: "auto", height: "auto", background: "transparent" }}
                >
                  <Link to="/login" className="land-cta">
                    <Sparkles size={15} /> get started
                  </Link>
                </GlareHover>
                <Link to="/studio" className="land-ghost">
                  <Download size={15} /> see a sample
                </Link>
              </div>

              <div className="land-promises">
                {["no credit card", "cancel anytime", "made for creators"].map((item) => (
                  <span key={item} className="lowercase">
                    <Check size={13} style={{ color: "oklch(76% 0.17 50)" }} /> {item}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* ------------------------------------------------------------ footer */}
      <footer className="land-foot">
        <div className="land-wrap">
          <div className="land-foot-in">
            <p className="land-foot-word">
              {BRAND.full}.
              <br />
              <span>{BRAND.tagline}</span>
            </p>

            <div className="land-foot-links">
              <a href="#features">features</a>
              <a href="#how">how it works</a>
              <Link to="/login">sign in</Link>
              <Link to="/studio">open studio</Link>
              <span
                className="font-mono"
                style={{ fontSize: 10, letterSpacing: "0.12em", textTransform: "uppercase" }}
              >
                © rrk shorts
              </span>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
