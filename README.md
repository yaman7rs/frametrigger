# FrameTrigger

*Supported by Yeezko* · A timing assistant for **The Seven Deadly Sins: Origin**.
Not affiliated with or endorsed by Netmarble.

FrameTrigger watches one small part of your screen, like the boss's **stun ring**, and at the exact
right moment it either:

- **Assist** (default): plays a countdown, and you press your ult on the last beep.
- **Auto:** presses your ult key for you, while you play everything else
  (Settings → At the moment).

## What it can watch

- **Stun ring** (recommended for Gowther): the boss stun circle whose gold ring empties.
  FrameTrigger measures the ring many times a second, predicts the exact moment it will be empty,
  and counts back the time your ult needs to land (about 2.06 s for Gowther). Effects flashing over
  the circle are ignored.
- **Stun bar**: a marker moving along a straight bar.
- **Cue**: a picture that shows up; the moment is a set time after it appears.

## Getting started

1. **Install:** run `FrameTrigger.exe`. If Windows says **"Windows protected your PC"**, click
   **More info → Run anyway**. This shows up because the app is new and unsigned.
2. **Game settings:** set the display mode to **Borderless** or **Windowed**, and cap the FPS at a
   number your PC always holds.
3. **Create a setup:** go to **Create setup → Stun ring**. In a fight, while the boss is stunned,
   press **F9** and drag a box around the stun circle. FrameTrigger finds the gold ring by itself.
4. **Start:** press **F8** (or **Start**). When the ring is about to run out you hear
   *tick, tick, BEEP*. Press **R** on the BEEP.
5. **Tell it the result:** after each try, click **Stun got extended** or **Not extended**.
   Once one works, FrameTrigger shows the timing of your successful presses and offers it as
   **Use suggested timing**.
6. **Optional, Settings → Find my timing:** this measures your personal delay (Bluetooth headphones
   add a lot) and moves the countdown to make up for it.
7. **Optional, Auto mode:** switch it on in Settings → At the moment, then press **Test the key press in
   3 s** while the game is open. If Gowther doesn't ult, click **Restart as admin**.

## Sharing

**My Setups → Export** saves a setup as a small `.ftsetup` file you can send to friends, and
**Import** loads one. A setup is only settings and pictures; it can't run anything on your PC.
Old Ult Trigger profiles (`.ultprofile`) can be imported too. If you used Ult Trigger 0.2 on this
PC, your setup moves over automatically the first time you start FrameTrigger.

**FrameTrigger Setups** lists ready-made setups published by the developer. Copy one to My Setups
to use and change it. Updates never touch your copies.

## Good to know

- The game itself adds a small random delay to key presses, so even perfect timing can't extend
  every stun.
- FrameTrigger has been tested on a real 7DS Origin recording and in a simulated fight, but not
  yet live in the game on Windows. Your first sessions are the real test.
- **Privacy:** everything stays on your PC. See [docs/PRIVACY.md](docs/PRIVACY.md).
- **Your responsibility:** the game's terms forbid automation tools. Auto mode presses keys through
  Windows like a keyboard macro, and it is not hidden from anything. Assist mode presses nothing, but
  it is still a third-party program. You use either at your own risk.

## For developers

See [docs/DEVELOPER.md](docs/DEVELOPER.md).
