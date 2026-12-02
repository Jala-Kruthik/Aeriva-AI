/* ==========================================================================
   AERIVA AI — STADIUM BROADCAST ANIMATION ENGINE (60FPS, FREEZE-SAFE)
   One-shot GSAP choreography + IntersectionObserver reveals + CSS GPU motion.
   Zero blocking RAF loops, zero ScrollTrigger/Lenis overhead.
   ========================================================================== */

(function () {
    'use strict';

    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const isTouchDevice = ('ontouchstart' in window) || navigator.maxTouchPoints > 0;
    const hasGSAP = () => typeof gsap !== 'undefined';

    if (prefersReducedMotion) {
        document.documentElement.classList.add('reduced-motion');
        return;
    }

    // -----------------------------------------------------------------------
    // 1. PUNCHY SESSION INTRO CURTAIN
    // -----------------------------------------------------------------------
    let introPlayed = false;
    function playPageIntro() {
        if (introPlayed || sessionStorage.getItem('aeriva_intro_played')) {
            animateVisibleStage();
            return;
        }
        introPlayed = true;
        sessionStorage.setItem('aeriva_intro_played', '1');

        const overlay = document.createElement('div');
        overlay.className = 'aeriva-intro-overlay';
        overlay.innerHTML = '<div class="intro-brand-mark">AERIVA AI</div>';
        document.body.appendChild(overlay);

        const brand = overlay.querySelector('.intro-brand-mark');

        let finished = false;
        const finishIntro = () => {
            if (finished) return;
            finished = true;
            overlay.classList.add('done');
            setTimeout(() => overlay.remove(), 280);
            animateVisibleStage();
        };

        // Hard failsafe so intro overlay can never block the page
        setTimeout(finishIntro, 1400);

        if (hasGSAP()) {
            const tl = gsap.timeline({ onComplete: finishIntro });
            tl.to(brand, {
                opacity: 1,
                y: 0,
                rotateX: 0,
                duration: 0.36,
                ease: 'power3.out',
                delay: 0.05
            })
            .to(brand, {
                scale: 1.06,
                duration: 0.14,
                ease: 'power2.inOut',
                yoyo: true,
                repeat: 1
            })
            .to(overlay, {
                opacity: 0,
                duration: 0.22,
                ease: 'power2.in'
            });
        } else {
            setTimeout(() => brand.classList.add('reveal'), 60);
            setTimeout(finishIntro, 820);
        }

        overlay.addEventListener('click', finishIntro, { once: true });
    }

    // -----------------------------------------------------------------------
    // 2. HERO ENTRANCE CHOREOGRAPHY (AUTH + DASHBOARD)
    // -----------------------------------------------------------------------
    function animateAuthHero() {
        const authScreen = document.getElementById('authScreen');
        if (!authScreen || authScreen.classList.contains('hidden')) return;

        if (!hasGSAP()) return;

        const lockup = authScreen.querySelector('.brand-lockup-volt');
        const headline = authScreen.querySelector('.volt-hero-headline');
        const sub = authScreen.querySelector('.volt-hero-sub');
        const sticker = authScreen.querySelector('.volt-lvlup-sticker');
        const authCard = authScreen.querySelector('.arena-auth-card');

        const targets = [lockup, headline, sub].filter(Boolean);
        if (targets.length) {
            gsap.fromTo(targets,
                { opacity: 0, y: 24 },
                { opacity: 1, y: 0, duration: 0.5, stagger: 0.08, ease: 'power3.out', clearProps: 'transform,opacity' }
            );
        }
        if (sticker) {
            gsap.fromTo(sticker,
                { opacity: 0, scale: 0.4, rotation: -35 },
                { opacity: 1, scale: 1, rotation: -10, duration: 0.55, delay: 0.25, ease: 'back.out(1.7)', clearProps: 'transform,opacity' }
            );
        }
        if (authCard) {
            gsap.fromTo(authCard,
                { opacity: 0, y: 28, scale: 0.97 },
                { opacity: 1, y: 0, scale: 1, duration: 0.5, delay: 0.15, ease: 'power3.out', clearProps: 'transform,opacity' }
            );
        }
    }

    function animateDashboardEntry() {
        const dash = document.getElementById('dashboardScreen');
        if (!dash || dash.classList.contains('hidden')) return;

        const vitalCards = dash.querySelectorAll('.vitals-grid .vital-card');
        if (hasGSAP() && vitalCards.length) {
            gsap.fromTo(vitalCards,
                { opacity: 0, y: 20, scale: 0.96 },
                { opacity: 1, y: 0, scale: 1, duration: 0.45, stagger: 0.08, ease: 'power3.out', clearProps: 'transform,opacity' }
            );
        }

        const welcomeHero = dash.querySelector('.welcome-strip');
        if (welcomeHero && !welcomeHero.dataset.wipedOnce) {
            welcomeHero.dataset.wipedOnce = '1';
            triggerHeroWipe(welcomeHero);
        }
    }

    function animateVisibleStage() {
        const authScreen = document.getElementById('authScreen');
        if (authScreen && !authScreen.classList.contains('hidden')) {
            animateAuthHero();
        } else {
            animateDashboardEntry();
        }
        initScrollReveals();
    }

    // -----------------------------------------------------------------------
    // 3. SAFE INTERSECTION REVEALS (CARDS NEVER GET STUCK INVISIBLE)
    // -----------------------------------------------------------------------
    let revealObserver = null;

    function initScrollReveals(scope = document) {
        const selector =
            '.vital-card, .timeline-panel, .stat-panel, .precaution-pillar-card, ' +
            '.next-day-planner-panel, .next-day-meal-card, .account-panel, ' +
            '.brand-logo-card, .monthly-stat-card, .danger-zone-card, .food-siren-banner';

        const cards = scope.querySelectorAll(selector);
        if (!cards.length) return;

        if (!revealObserver && 'IntersectionObserver' in window) {
            revealObserver = new IntersectionObserver((entries) => {
                entries.forEach((entry, idx) => {
                    if (entry.isIntersecting) {
                        const el = entry.target;
                        el.classList.remove('reveal-pending');
                        el.classList.add('revealed', 'aeriva-card-pop');
                        el.style.animationDelay = `${(idx % 4) * 55}ms`;
                        revealObserver.unobserve(el);
                    }
                });
            }, { threshold: 0.05, rootMargin: '0px 0px -20px 0px' });
        }

        cards.forEach((card) => {
            if (card.dataset.aerivaRevealed) return;
            card.dataset.aerivaRevealed = '1';
            card.classList.add('scroll-reveal');

            // Only animate via observer if card is inside a visible container
            const rect = card.getBoundingClientRect();
            const isVisibleInDOM = rect.width > 0 && rect.height > 0;

            if (isVisibleInDOM && revealObserver) {
                card.classList.add('reveal-pending');
                revealObserver.observe(card);
                // Hard failsafe so card never stays invisible
                setTimeout(() => {
                    card.classList.remove('reveal-pending');
                    card.classList.add('revealed');
                }, 650);
            } else {
                card.classList.add('revealed');
            }
        });
    }

    // -----------------------------------------------------------------------
    // 4. STAGGERED ROW ENTRANCE FOR DYNAMIC LISTS (ROUTINE, FOOD, NEXT-DAY)
    // -----------------------------------------------------------------------
    function applyRowStagger(container) {
        if (!container) return;
        const items = Array.from(container.children);
        items.forEach((item, index) => {
            item.classList.remove('aeriva-row-enter');
            item.style.animationDelay = `${Math.min(index, 10) * 45}ms`;
            // Trigger class cleanly on next frame
            requestAnimationFrame(() => item.classList.add('aeriva-row-enter'));
        });
    }

    function initDynamicListStagger() {
        const listIds = [
            'routineList',
            'foodList',
            'nextDayMealGrid',
            'exerciseBreakdownList',
            'monthlyFoodListContainer'
        ];

        listIds.forEach((id) => {
            const el = document.getElementById(id);
            if (!el || el.dataset.staggerObserved) return;
            el.dataset.staggerObserved = '1';

            const mo = new MutationObserver(() => {
                applyRowStagger(el);
            });
            mo.observe(el, { childList: true });
        });
    }

    // -----------------------------------------------------------------------
    // 5. RAF-THROTTLED PER-CARD TILT (ZERO GLOBAL MOUSEMOVE POLLING)
    // -----------------------------------------------------------------------
    function initCardTilt() {
        if (isTouchDevice) return;

        const tiltCards = document.querySelectorAll(
            '.vital-card, .precaution-pillar-card, .next-day-meal-card, .brand-logo-card, .arena-auth-card'
        );

        tiltCards.forEach((card) => {
            if (card.dataset.tiltBound) return;
            card.dataset.tiltBound = '1';
            card.classList.add('tilt-card');

            let rafId = null;

            card.addEventListener('pointermove', (e) => {
                if (e.pointerType && e.pointerType !== 'mouse') return;
                if (rafId) cancelAnimationFrame(rafId);

                const clientX = e.clientX;
                const clientY = e.clientY;

                rafId = requestAnimationFrame(() => {
                    const rect = card.getBoundingClientRect();
                    if (!rect.width || !rect.height) return;
                    const x = (clientX - rect.left) / rect.width;
                    const y = (clientY - rect.top) / rect.height;

                    const tiltX = (y - 0.5) * -5;
                    const tiltY = (x - 0.5) * 5;
                    const shadowX = (5 - tiltY * 0.5).toFixed(1);
                    const shadowY = (5 + tiltX * 0.5).toFixed(1);

                    card.style.transform = `perspective(900px) rotateX(${tiltX.toFixed(2)}deg) rotateY(${tiltY.toFixed(2)}deg) translateY(-2px)`;
                    card.style.boxShadow = `${shadowX}px ${shadowY}px 0 var(--ink)`;
                });
            }, { passive: true });

            card.addEventListener('pointerleave', () => {
                if (rafId) cancelAnimationFrame(rafId);
                card.style.transform = '';
                card.style.boxShadow = '';
            }, { passive: true });
        });
    }

    // -----------------------------------------------------------------------
    // 6. NUMBER COUNT-UP HELPER
    // -----------------------------------------------------------------------
    window.aerivaCountUp = function (element, targetValue, duration = 520, suffix = '') {
        if (!element) return;
        const target = parseFloat(targetValue);
        if (prefersReducedMotion || isNaN(target)) {
            element.textContent = targetValue + suffix;
            return;
        }

        const startValue = parseFloat(String(element.textContent).replace(/,/g, '')) || 0;
        if (startValue === target) return;

        const startTime = performance.now();
        element.classList.add('count-up', 'animating');

        function step(now) {
            const elapsed = now - startTime;
            const progress = Math.min(elapsed / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            const current = startValue + (target - startValue) * eased;

            if (Number.isInteger(target)) {
                element.textContent = Math.round(current) + suffix;
            } else {
                element.textContent = current.toFixed(1) + suffix;
            }

            if (progress < 1) {
                requestAnimationFrame(step);
            } else {
                element.textContent = target + suffix;
                element.classList.remove('animating');
            }
        }
        requestAnimationFrame(step);
    };

    // -----------------------------------------------------------------------
    // 7. TAB & ACCOUNT SECTION SWITCH CHOREOGRAPHY
    // -----------------------------------------------------------------------
    function triggerHeroWipe(hero) {
        if (!hero) return;
        hero.classList.remove('wipe-active');
        void hero.offsetWidth;
        hero.classList.add('hero-wipe-transition', 'wipe-active');
        setTimeout(() => hero.classList.remove('wipe-active'), 550);
    }

    function initTabSwitchAnimation() {
        const originalSwitch = window.switchDashboardTab;
        if (typeof originalSwitch === 'function') {
            window.switchDashboardTab = function (tab) {
                originalSwitch(tab);

                const viewMap = {
                    'routine': 'dashboardView1',
                    'fitness': 'dashboardView2',
                    'dashboard2': 'dashboardView2',
                    '2': 'dashboardView2',
                    'precautions': 'dashboardView3',
                    'dashboard3': 'dashboardView3',
                    '3': 'dashboardView3',
                    'guidance': 'dashboardView3',
                    'account': 'dashboardView4',
                    'dashboard4': 'dashboardView4',
                    '4': 'dashboardView4',
                    'profile': 'dashboardView4'
                };

                const viewId = viewMap[tab] || 'dashboardView1';
                const view = document.getElementById(viewId);

                if (view && !view.classList.contains('hidden')) {
                    view.classList.remove('tab-flip-enter');
                    void view.offsetWidth;
                    view.classList.add('tab-flip-enter');

                    const hero = view.querySelector('.tab2-hero-banner, .precautions-hero-card, .account-hero-card') ||
                                 (viewId === 'dashboardView1' ? document.querySelector('.welcome-strip') : null);
                    triggerHeroWipe(hero);

                    // Reveal cards inside newly visible tab
                    view.querySelectorAll('.scroll-reveal').forEach((c, idx) => {
                        c.classList.remove('reveal-pending', 'aeriva-card-pop');
                        void c.offsetWidth;
                        c.classList.add('revealed', 'aeriva-card-pop');
                        c.style.animationDelay = `${(idx % 5) * 45}ms`;
                    });

                    initCardTilt();
                }
            };
        }

        const originalAccSwitch = window.switchAccountSection;
        if (typeof originalAccSwitch === 'function') {
            window.switchAccountSection = function (sectionKey) {
                originalAccSwitch(sectionKey);
                const panel = document.getElementById(`accSection-${sectionKey}`);
                if (panel) {
                    panel.classList.remove('tab-flip-enter');
                    void panel.offsetWidth;
                    panel.classList.add('tab-flip-enter');
                    initCardTilt();
                }
            };
        }
    }

    // -----------------------------------------------------------------------
    // 8. 3D BUTTON PRESS PHYSICS
    // -----------------------------------------------------------------------
    function initButtonPress() {
        const buttons = document.querySelectorAll(
            '.corner-dash-btn, .hud-logout-btn, .neon-button, .mini-button, ' +
            '#launchExerciseModeBtn, #popupCompleteBtn, .aeriva-action-btn, .chip-btn, ' +
            '.brand-action-btn, .siren-primary-btn, .siren-scan-btn, .chrono-preset-btn'
        );
        buttons.forEach((btn) => btn.classList.add('btn-3d'));
    }

    // -----------------------------------------------------------------------
    // 9. FLOATING +XP TOAST BURST & CONFETTI CELEBRATIONS
    // -----------------------------------------------------------------------
    function spawnXPBurst(points) {
        if (!points || points <= 0) return;
        const xpEl = document.getElementById('xpValue');
        let left = window.innerWidth - 140;
        let top = 56;

        if (xpEl) {
            const rect = xpEl.getBoundingClientRect();
            if (rect.width > 0) {
                left = rect.left + rect.width / 2;
                top = rect.bottom + 8;
            }
        }

        const toast = document.createElement('div');
        toast.className = 'xp-float-burst';
        toast.textContent = `+${points} XP ⚡`;
        toast.style.left = `${left}px`;
        toast.style.top = `${top}px`;
        document.body.appendChild(toast);

        setTimeout(() => toast.remove(), 1450);

        if (points >= 25 && typeof window.aerivaConfetti === 'function') {
            window.aerivaConfetti();
        }
    }

    function initXPBurstHook() {
        const originalAddXP = window.addXP;
        if (typeof originalAddXP === 'function' && !originalAddXP._aerivaWrapped) {
            const wrapped = function (points) {
                const res = originalAddXP.apply(this, arguments);
                spawnXPBurst(points);
                return res;
            };
            wrapped._aerivaWrapped = true;
            window.addXP = wrapped;
        }
    }

    window.aerivaConfetti = function () {
        if (prefersReducedMotion) return;

        const container = document.createElement('div');
        container.className = 'confetti-container';
        document.body.appendChild(container);

        const colors = ['#C6FF00', '#FF4D2E', '#2B3BFF', '#FFC400', '#00D1A0', '#FF7AC6'];
        const count = 48;

        for (let i = 0; i < count; i++) {
            const piece = document.createElement('div');
            piece.className = 'confetti-piece';
            piece.style.left = `${Math.random() * 100}%`;
            piece.style.top = `${-10 - Math.random() * 15}%`;
            piece.style.backgroundColor = colors[Math.floor(Math.random() * colors.length)];
            piece.style.width = `${6 + Math.random() * 7}px`;
            piece.style.height = `${6 + Math.random() * 7}px`;
            piece.style.animationDelay = `${Math.random() * 0.4}s`;
            piece.style.animationDuration = `${1.4 + Math.random() * 0.9}s`;
            container.appendChild(piece);
        }

        setTimeout(() => container.remove(), 2600);
    };

    // -----------------------------------------------------------------------
    // 10. DASHBOARD VISIBILITY OBSERVER (ANIMATES WHEN LOGGING IN)
    // -----------------------------------------------------------------------
    function initScreenTransitionObserver() {
        const dash = document.getElementById('dashboardScreen');
        if (!dash || dash.dataset.visObserved) return;
        dash.dataset.visObserved = '1';

        const mo = new MutationObserver(() => {
            if (!dash.classList.contains('hidden')) {
                animateDashboardEntry();
                initScrollReveals(dash);
                initCardTilt();
                initButtonPress();
            }
        });
        mo.observe(dash, { attributes: true, attributeFilter: ['class'] });
    }

    // -----------------------------------------------------------------------
    // 11. TRAINER VIDEO MANIFEST HELPERS (PRESERVED COMPATIBILITY)
    // -----------------------------------------------------------------------
    let trainerVideoManifest = null;
    let currentVideoMode = 'canvas';

    async function loadVideoManifest() {
        try {
            const resp = await fetch('/static/videos/manifest.json');
            if (resp.ok) {
                trainerVideoManifest = await resp.json();
            }
        } catch (_) {}
    }

    window.aerivaGetVideoInfo = function (exerciseKey) {
        if (!trainerVideoManifest) return null;
        const k = (exerciseKey || '').toLowerCase().replace(/[-\s]/g, '_');
        return (trainerVideoManifest.exercises && trainerVideoManifest.exercises[k]) || null;
    };
    window.aerivaGetVideoMode = () => currentVideoMode;
    window.aerivaSetVideoMode = (mode) => {
        currentVideoMode = mode;
        document.dispatchEvent(new CustomEvent('aeriva-video-mode-change', { detail: { mode } }));
    };
    window.aerivaVideoExists = async (url) => {
        try {
            const resp = await fetch(url, { method: 'HEAD' });
            return resp.ok;
        } catch {
            return false;
        }
    };

    // -----------------------------------------------------------------------
    // INIT
    // -----------------------------------------------------------------------
    function init() {
        initButtonPress();
        initDynamicListStagger();
        initTabSwitchAnimation();
        initXPBurstHook();
        initScreenTransitionObserver();
        initCardTilt();
        playPageIntro();
        loadVideoManifest();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

})();
