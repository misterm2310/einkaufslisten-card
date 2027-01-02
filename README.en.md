<img src="docs/icon.png" width="96" align="right" alt="Icon">

# 🛒 Shopping list for Home Assistant

🇩🇪 **Deutsch?** → [README auf Deutsch](README.md)

**The family shopping list right in your dashboard.** Several stores, categories, recipes and live sync on every phone. Every item shows who added it. Bought things get checked off and stay as “bought before”, so next time they are back on with a single tap.

One click opens it right in your Home Assistant: [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=misterm2310&repository=einkaufslisten-card&category=integration) [![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=einkaufsliste) [![Downloads](https://img.shields.io/github/downloads/misterm2310/einkaufslisten-card/total?label=Downloads)](https://github.com/misterm2310/einkaufslisten-card/releases)

> ✅ **Official in HACS** (since 4 Nov 2026): just search HACS for **Einkaufsliste**, no custom repository needed any more. 🎉

> 🌍 The card was written in German and speaks English whenever your Home Assistant is not set to German (or with `language: en`). On a fresh English install the default stores, categories and recipe groups are English too. Your own entries are never translated. Spot a German leftover? Please open an issue.

![Preview – shopping list light and dark](docs/screenshot.png)

<details><summary>🛒 See shop mode</summary>

![Shop mode](docs/screenshot-laden.png)

</details>

---

## ✨ What can it do?

- 🏪 **Several stores**, each with its own tab – in the shop the list jumps to the right one by itself.
- 👨‍👩‍👧‍👦 **For the whole family**, live on every phone, no admin rights needed.
- ⚡ **Quick to add** with suggestions, quantities (“3 milk”), photos and barcodes.
- 🍽️ **Recipes** with cooking mode, meal plan and ingredients onto the list with one tap.
- 🛒 **Shop mode** with big rows – and a 📱 **offline app** that works without network.
- 🗣️ **Alexa**, 🥫 Grocy, 🏷️ offers, ⚠️ recall warnings, 🤖 AI cooking ideas and much more.
- 🌍 German & English, everything stays **local** in Home Assistant.

<details><summary>📋 All features in detail</summary>

| Feature | How it works |
|---|---|
| 🏪 **Several stores** | Each store gets its own tab. When your location says you're at a store, the list jumps there. |
| 🗂️ **Categories** | Fruit & vegetables, frozen … The list guesses the category itself (“yogurt” → dairy). |
| 👨‍👩‍👧‍👦 **For the whole family** | Everyone with an HA user can join, no admin rights needed. Live on every phone. |
| ♻️ **Nothing gets lost** | Checked items move down to “Done”. Tap the circle again = back on the list. |
| 🏷️ **For whom & who** | *Cheese (for Grandma)* – and in small print who added it. |
| ⚡ **Quick entry** | “3 milk” or “500 g flour” – quantity and name are recognised, one entry is always one product. Suggestions bring back everything from last time (the quantity only while **⚙️ → Extras → 🔢 Remember quantity** is on; off = everything goes on with 1). Removing the “?” from “Milk?” simply turns it into the known “Milk” – no error message. After just **1–2 letters** you also get suggestions from a built-in list of ~1400 common products (with category, German only). |
| 🍽️ **Recipes** | Ingredients onto the list with one tap, scaled for x people. Cook mode, photos, sharing and import (links and US measures too). On the list every recipe has its own colour (thin stripe on the right, the recipe name below the item has a frame in the same colour – tap it to jump to the recipe, except in store mode); the editor has 🏷️ nicknames for ingredients and 💾 save & continue. **📅 Meal plan** (can be switched off per person under 👁️ View)**:** every recipe can be set to “💭 Wish” or “📅 This week”; the planned ones are shown at the top, plus “All ingredients to the list” (shows each planned recipe one after the other with the number of people and ingredients to untick). |
| 🔍 **Barcodes** | Scan in the HA app or with the phone camera in the offline app: add at home, check off in the store. |
| 🔁 **“Was out!”** | ⇄ on the item: here again next time, or move it to another store. The list notices what's often missing. |
| 🛒 **Shop mode** | Big rows, checking off only – one hand on the cart. At the bottom “Just ticked off”: ticked something by mistake? Tap ↩️ and it is back with its note and quantity. |
| 📱 **Offline app** | The complete card as a phone app that opens without a connection. Changes are sent later. |
| ⏲️ **Cooking times** | Cheat sheet by appliance: 🍲 stove, 🔥 oven, 💨 air fryer. |
| 🧹 **Cleanup** | Once a week old items get **checked off**, nothing is deleted. On/off, day and time right in the card (⚙️ → Cleanup). |
| 👁️ **List view** | Decide what an item shows (quantity, notes, who, when, photo, star …) – default for everyone in ⚙️, **per person** at the very bottom with “👁️ View” (no PIN). Both are **collapsible boxes** (font size · top & when adding · on the item), only one is open at a time. |
| 🟢 **Top bar** | On every page: connected / waiting / offline, 🔓 lock now (with PIN) and the version. |
| 🔒 **PIN** | Settings (the gear) only with a PIN – the list stays open for everyone. |
| 📌 **Sidebar** | If you like, its own entry in the sidebar on the left (the list on the full page, no dashboard of its own). **Off** by default: Devices & services → Einkaufsliste → Configure → “Show in sidebar”. |
| 🧺 **Partly bought** | Only got 2 of 3? Press and hold the item → **Partly** → “2x”. What you bought counts as checked off, the rest stays open (“1x”). |
| 🤔 **Quantity check** | For unusually large amounts (“30 milk”, “300 eggs”) the card briefly asks “Really 30?” – with “Last time it was 2x” when it knows. |
| ⭐ **Recipe stars** | Everyone gives their own 1–5 stars per recipe, the average is shown (e.g. ★★★★☆ 4.3). The ⭐ button next to the search sorts by **family favourite**. |
| 📊 **Statistics** | ⚙️ → Data → Statistics: items bought most, purchases per store (with the 🧾 log in €), person and month. |
| 🎫 **Guest link** | A link with PIN for neighbours or babysitters, without an HA account: only see the open list and check off, 24 hours at most. |
| 📸 **Text from photo** | Photograph a shopping note or receipt; the card reads the text right on the device (handwriting only with luck – text can be corrected first). Headings like “Aldi:” on the note assign items to that store; with a receipt you can tap the right amount if there are several. **📷 Photo – one button for everything** (recipe editor, top right at “Inputs”, and “Suggest a recipe”): the card checks by itself whether there is text on the image. Without text (e.g. a cake photo) it simply becomes the recipe photo. With text on it, you get asked: **“📖 Read recipe”** or **“🍽️ Photo of the dish”**. Read recipe works like this: photograph one or more cookbook pages – name, ingredients and steps are suggested, the photos are added to the recipe. Also: 🩺 health light (also as sensor `sensor.einkaufsliste_gesundheit`), 🐞 error log, 🧲 merge products. **Two-column recipe cards** (e.g. from TikTok) are read column by column: title first, then left and right separately; “storage”, “tip” & co. stay out of the ingredients, a **Thermomix block** only when you say yes (from 2.76.28). **🤖 AI reads the photo:** with “AI cooking” on (and privacy off) the card asks whether the AI should read the photo – more accurate, also for handwriting. Your AI provider in Home Assistant needs an `ai_task` entity that understands images; the photo is then sent to that provider. The AI also fills servings and duration when they are empty. **Privacy:** the whole photo goes to your AI provider (only on request; it is kept briefly in the media folder of Home Assistant and deleted afterwards); with “Privacy on” nothing is sent. If it fails, the card reads it itself. |
| 🌍 **German & English** | The card speaks the language of Home Assistant. |

Empty input fields show an example (for the quantity one that fits the product, e.g. “2 L”), and the guides come in light and dark (like the card). Plus lots of small things: photos per product, nicknames for finding (“Kleenex” finds tissues, nothing is rewritten), learned typos, store brands when scanning, duplicate finder, history, backup, a mascot 🛒😊 and more.

**🗣️ With Alexa:** “Alexa, add milk to my shopping list” – and the milk lands on *this* list (see ⚙️ Settings → “Alexa & other lists”).

</details>

---

## 📦 Installation

1. Open **HACS** (from Home Assistant 2026.11: **Settings → Marketplace**) and search for **Einkaufsliste**. Or simply tap “Open in HACS” above.
2. **Download**, then **restart Home Assistant**.
3. **Settings → Devices & services → Add integration → Einkaufsliste** → Submit, done. 🎉 (Cleanup day and time are set later in the card: ⚙️ → Cleanup.)
4. Dashboard → **Edit → Add card → Einkaufsliste**.

```yaml
type: custom:einkaufsliste-card
```

> 🙌 No need to add a resource by hand – the integration does it.
> Card looks odd after an update? Pull down to refresh in the app or press Ctrl+F5 in the browser.

<details><summary>Plan B: Einkaufsliste doesn't show up yet? (as a custom repository)</summary>

In HACS open **⋮ → Custom repositories** at the top right, add `https://github.com/misterm2310/einkaufslisten-card`, type **Integration**, **Add**. Then continue with step 1.
</details>

<details><summary>Without HACS (manually)</summary>

Copy `custom_components/einkaufsliste` to `/config/custom_components/einkaufsliste` and restart Home Assistant.
</details>

---

## 👆 How to use it

<details><summary>Adding, checking off, swiping, shop mode, opening hours, branches and recipes – <i>expand</i></summary>

**Adding:** type a name, tap the green ✔. Several at once? Type, dictate (known products also without commas) or paste “milk, bread and 6 eggs” and tap **✂️ Add separately** (✔ keeps it as one item; if one is already open at another store, the list asks). The buttons below: 🔢 quantity · ✏️ own note · 👤 for whom · 📷 photo (on the phone: 📷 camera · 🖼️ gallery · 📋 paste · 🔎 search photo – over https the camera opens right inside the card; in the HA app over the local http address the gallery opens straight away. On a PC: a window to drag into, **Ctrl + V** (e.g. a screenshot of a flyer) or choose a file) · ⭐ all favourites onto the list (mark a product with “⭐ Favourite” when editing; whatever is already on it is not added twice) · 🧽 clear. Store and category are usually picked correctly already. A store is missing? Pick **“➕ New store …”** in the list – just type the name, the rest later in ⚙️. 🎨 Well-known chains (Aldi, Lidl, Rewe, Edeka, dm, Rossmann …) get their logo colour right away; in ⚙️ → Stores this happens while you type, and a colour you picked yourself sticks.

**In the list:**
- ⭕ **Circle** = check off. Under “Done” once more = back on the list.
- 👆 **Swipe** (on the phone): swipe a row **to the left** = check off ✔, swipe a done row **to the right** = back on the list ↩.
- ↩️ **Checked off by accident?** “Undo” shows at the bottom for 3 seconds (only for whoever checked it off). After “Scan several” / “Scan & check off” “Undo” shows for 5 seconds for the item scanned last.
- ⇄ = was out (stays open marked “was out”, or moves to another store) or **❌ Wasn't there**: you no longer need it – the item stays greyed out with “❌ wasn't there” for everyone for 2 days, then it is checked off without buying (does not count as bought). Don't want the button? Turn it off under ⚙️ → List view.
- 🤷 **“Anywhere”** = items without a fixed store. They show up in **every** store tab (tagged “🤷 Anywhere”) – wherever you happen to be. Check off = gone everywhere. If a store does not sell such a product (e.g. cola at a drugstore), switch on **“Do not show Anywhere items here”** in that store’s settings (then **all** Anywhere items are hidden there). Hide just **one** item? Right when adding, with **🤷 Anywhere** tap **🚫 Not at …** (it unfolds) – or later tap the item → **🚫 Not at …** → tick the stores (e.g. cola everywhere except the drugstore, but milk there too). On the item the “Anywhere” question mark then turns into a red 🚫 (where exactly: hover or tap). The list remembers the ticks for the product – after tidying up, cola comes back with “Not at …” – and checked off in a store such an item stays “Anywhere” (it still counts for “Available at”). Always one store? Just pick the store when editing. Moving one to a store with ⇄ simply relocates it, nothing is left under “Done”. The other way round works too: ⇄ → **🤷 Anywhere**. Checked off in a store tab, it belongs to that store from then on (there under “Done”, gone from the others) – and comes back there next time.
- **Long-press** = menu: edit, move, quantity, category, photo, barcode, info, 🗑️ delete. In **shop mode** only the essentials: edit, quantity, partly, barcode, photo.
- 🗑️ **Delete in the menu** doesn't delete right away: after the ⚙️ PIN (if set) it takes you to ⚙️ → Products → “Delete shopping list products” with the item name already in the search. That way nobody deletes anything by accident while shopping.
- 🔎 **Search photo** (at the 📷, products only; in the catalogue as a “Search photo” button for products without a barcode): Home Assistant searches **Open Food Facts** by name and shows up to 4 photos to choose from – tap = take it. It asks the new Open Food Facts search first (the old one only as a fallback), searches for the name alone first and name + note/brand only in addition, and checks up to 24 hits for photos. Handy for products without a barcode. Your own photos stay, the new one is added. Only on request, never automatically.
- **Tap the quantity** = [−] 2x [＋]. In that row **swipe** (anywhere from − to ＋, ‹ ›): right = more, left = less, every step and every tap on − / ＋ vibrates briefly (not on iPhone, Apple does not allow it), letting go saves.
- ✨ = new since you last looked; the red number on a tab shows how much is new there.
- The **shopping cart** at the top left takes you back to the shopping list from anywhere (recipes, settings …).
- At the very bottom, below the list, **📖 Guide** opens a guide for the whole family – including the app link to copy.

**In the store:** the **🏪 store** at the top right switches on **shop mode**. No connection? Keep checking off, the bar at the top shows ⏳ in orange and everything is sent later. The **🧮 calculator** (left of 💳, only in shop mode) is there for quick sums: + − × ÷ and % – with **operator precedence** (2 + 3 × 8 = 26), the whole calculation shows at the top, keys vibrate briefly, ← takes you back to your place in the list. If you reopen the list in the middle of shopping (something checked off in the last 30 minutes), shop mode jumps to the **first open item** by itself. The Below the list, **🔊 Read aloud** reads out the open items. Set the **vibration** under 👁️ View (Off/Low/Normal/Strong). Enter **🕒 opening hours** in ⚙️ → Stores (optional, also several time slots a day, copyable to other days, with “＋ Branch” its own times for each branch, e.g. 3× K&K, with “🌐 Times from OpenStreetMap” fetched from the web on tap (Home Assistant asks, the times come from volunteers) and with “🎌 Holidays” per store: Automatic = all calendars of the Home Assistant “Holiday” integration, one specific calendar (e.g. a shop in Switzerland) or None for kiosks, petrol stations and the like): in the last hour the 🕒 clock in the tab turns **orange** (the time shows on hover), when a store is closed the tab turns **grey**, and pressing and holding the name shows the hours. **🗞️ Flyer link** per store (⚙️ → Stores): press and hold the name, then “Open flyer”. Only the address is stored, the card never fetches anything itself, and the page does not learn where you came from. **ℹ️ Profile** per store (⚙️ → Stores): 📍 address, 📞 phone, 🌐 website and 💡 your own tips (“parking at the back is free”). If there is something, the opening-hours window (press and hold the tab) shows an **ℹ️** next to the name – tap it to unfold everything, tap again to fold it: the address opens the map, the phone number calls. If you fetch the times from 🌐 OpenStreetMap, address, phone and website usually come along too (only into empty fields, also for each branch – which then gets its own ℹ️). The search looks around the address you entered (otherwise the zone or your home). Search doesn't find your store, or you call it something else (“DIY store” instead of “Jumbo”)? Instead of the name you can also enter the **OSM number** or the openstreetmap.org link (e.g. `W304790824`). It goes straight to openstreetmap.org and works even when the search servers are overloaded. **🏬 Branches:** if a store has branches, ⚙️ → Stores → “🏬 Edit branches” shows one short row per branch (name, address, whether times are set); order: drag the **⠿**. **✏️ Edit** opens a window of its own, like for recipes: name, 📍 address, 📞 phone, 💡 tips and the branch's opening hours. Only **💾 Save** stores it, **Cancel** leaves everything as it was, **🗑️ Delete** has to be tapped twice. “＋ Branch” opens the same window empty. The 🌐 website stays with the store, it applies to all branches. A store without branches works as before. **💡 icon** (between 💳 and the 🏪 store) keeps the screen on in shop mode – it switches off by itself when you leave. **In the HA app** this only works with its own setting: *Settings → Companion App → “Keep screen On”*. In store mode only **🔊 Read aloud** is left at the bottom (no “Next tidy-up”, no other buttons). While typing, the name exactly as typed comes first (“Pear” before “Pears”). When adding, the quantity button shows the chosen number in blue instead of “123”. “There are photos” shows a picture icon (stacked pictures for several); in store mode it sits on the right, where the offer sign used to be; the catalogue shows this icon for photos too.

**📍 Who's at the store right now?** If someone is in a zone of a store (or close to its address), its tab at the top gets a thick border – now also on the selected tab. Tap the store and the line above the list says **“📍 There right now: Marco, Jamila”** (names of the HA persons, for everyone who sees the list). Switch off: 👁️ View → “Someone is there right now”; with privacy on everything is off.

**Recipes:** create them in ⚙️ → Recipes (ingredients just like on the list, or paste an ingredient list or a recipe link). The **chef's hat** at the top: **Add to list** → tick what's missing → done. Next to the name you see the number of people and **⏱️ roughly how long it takes** (recipe editor “Time approx.” in minutes; if empty it is estimated from the steps and oven & co., then with “≈”; importing by recipe link takes the time from the page). Also 👥 people or 🍕 trays scaling, **🔥 Cook** (step by step, on the right only the **🥕 ingredients for this step** – detected from the text or set in the recipe editor via the 🥕 below the step; “📋 All ingredients” shows everything, the TV display does the same; “würzen” picks salt & pepper, “panieren” flour, eggs & breadcrumbs, “remaining ingredients” everything not used yet; tap an ingredient = crossed off, on the TV too; the editor warns when an ingredient isn't used in any step). **🟢 Being cooked right now:** when someone cooks, the recipe in the chef's hat has a green border with “Step 3 of 8 · name” (tap = cook along), and a green dot lights up on the chef's hat, **Share** (e.g. WhatsApp) and **⏲️ cooking times**. **🔗 Open original:** when importing by link the recipe remembers the source. Cook mode remembers the step per recipe and asks whether you want to continue there. **➕ Several recipes at once:** in cook mode tap ➕ at the top and pick a second recipe – tabs appear at the top to jump back and forth, the timers keep running for all of them, and while all of them are still at the people selection, a 💡 tip says which one to start with (the one with the longest time from its steps). The appliance box (e.g. oven) only appears after “Let's go”. **📝 Note after cooking:** after the last “Done” the list asks “Note for next time?” (e.g. “less salt”). The note shows right away in yellow at the top the next time you cook and in the recipe list. It is also listed in ⚙️ → Recipes → **Waiting for OK**: ✏️ opens the recipe to adjust it, 🗑️ (or ✕ while cooking) deletes the note everywhere. **💳 Card at a store:** when editing a card pick a store – in shopping mode there it is at the very top of “My cards” (📍), the others stay below. **🍟 Air fryer:** if a step has “Heißluftfritteuse” with mode, temperature and minutes and Airfryer Control is installed, the button in cook mode (for everyone, needs a current Airfryer Control) sends the values to the fryer – you start it on the device. **▥ Scan:** if a scanned item is already on the list, the list says “already on it”. Checked recipe ingredients disappear completely. The buttons are icons only; ⚙️ → Extras → **Labels** or a long press shows the text.

**🆕 Getting recipes & pantry staples** (from 2.76.28): **🔗 Recipe from link** (⚙️ → Recipes → “Recipe from link”, also under “Recipes from file”): paste a link – name, ingredients, steps, photo, time and source arrive at once, then the editor opens for checking. A link in the editor's “Paste ingredients” now fetches the steps too. **🍲 Mealie & other apps:** under “Recipes from file”, read the Mealie **.zip** (with photo) or just the **.json**; the general schema.org format (`recipeIngredient`, `recipeInstructions`, `recipeYield`, `totalTime`) works too – with or without underscores (`recipe_ingredient`, as in the Mealie export). Servings and nutrition come along, and ingredients keep the recipe's order. Quantity, unit, ingredient and note stay separate. One recipe → editor for checking, several → all are created. **🔥 Oven & air fryer automatically:** when importing (link, file, Mealie, photo) the list reads appliance, degrees, minutes and mode from the steps and adds them to “Oven & co.”, linked to exactly that step – for the air fryer, cook mode then shows the 🍟 button for Airfryer Control. Not every recipe is recognised, so check in the editor. **🧮 Nutrition per serving** (from 2.76.28): in the recipe editor below “Time approx.” (kcal, protein, fat, carbs, sugar, fibre, salt). Imports via link (Chefkoch & co.), file, Mealie and photo (photograph the nutrition table too) take them over; the recipe list shows them under the name. In the editor they are folded (the row shows a summary, tap to open). If AI cooking is on, **🤖 Estimate nutrition** roughly works them out from the ingredients (≈, please check). Ingredients always keep the order they were saved in. **🧂 Central pantry list** (⚙️ → Recipes → Pantry staples, with a switch, for everyone): salt, pepper, olive oil … then count as pantry staples in **all** recipes (not preselected for “Add to list”) – also for newly imported ones. Nicknames and plurals count. “Save” also switches the list on. There is only **one** pantry list: the 🧂 button on an ingredient in the recipe editor puts it on this list (on) or takes it off (off) – for all recipes. If something runs out, just tick it under “Add to list”. To start, take over the list from “🧂 Always at home” (AI cooking). **📷 Recipe from photos** now sorts into ingredients and steps by itself (even without headings) and drops clutter, e.g. from a TikTok or Instagram screenshot: follow, likes, @names, #tags, clock.

</details>

---

## 🔍 Scanning barcodes

<details><summary>Scan at home = add, scan in the shop = check off – <i>expand</i></summary>

The ▥ button at the top knows where you are:
- 🏠 **At home:** scan a pack → name, brand and category are filled in → ✔. With **“📦 Scan several”** every pack goes straight onto the list. Unknown ones are added as “❓ Unknown” – rename once and the list knows the barcode.
- ▥ **Assign a barcode later** (long-press → Barcode or ✏️ Edit → Assign barcode): if the product has a different name in the database than with you, you can choose individually whether name and/or note are taken over.
- ⌨️ **Type a barcode by hand** (from 2.76.33, like in the catalogue): the scanner shows **“⌨️ Enter by hand”** at the bottom – type the number below the bars, done. If scanning isn't possible (e.g. on a PC or with 🔒 privacy on), the input field opens straight away. At the top ▥ the scanner button is called **“⌨️ Type · 📦 Several”**: tap it and choose. In ✏️ Edit the saved barcodes show right in the form, with 🗑️ to delete.
- 🛒 **In the store** (store with a 📍 zone): every scanned pack is checked off on the list.

**Where does it work?**
- In the **Home Assistant app** (Android/iPhone) with its scanner – works over `http://` too.
- In the **offline app** with the phone camera. The first time, the phone asks whether the page may use the camera. Without a connection it only recognizes barcodes the list already knows; adding and checking off still work (sent later).
- **From 2.76.32:** in other phone browsers too (e.g. Samsung Internet or Chrome without the HA app scanner) all barcode buttons are there – scanning then uses the phone's own camera, like the 💳 loyalty cards. Needs an **https** address.
- No scanner in a desktop browser.

Product names come from **Open Food Facts**, **Open Beauty Facts** and **Open Products Facts** (Home Assistant needs internet for that). Store brands such as Milsani, ja! or Balea go straight to the right store; add your own per store in ⚙️ → Stores.

</details>

---

## 📱 Offline app

<details><summary>The whole card as an app on your phone – opens without network too – <i>expand</i></summary>

The **complete card** as its own app on your home screen – with recipes, cook mode, cooking times, settings and camera scanner. It opens **without a connection** with the last state.

1. Copy the address: in **⚙️ → App & info → Offline app** or in the **guide** (“📖 Guide” button at the very bottom) – so everyone without the gear can get it too.
2. Paste it into the phone's **browser** (Chrome or Safari, not the HA app).
3. Log in with your own Home Assistant user.
4. Browser menu → **“Add to Home screen”**.

> ⚠️ **Don't save the dashboard as a shortcut** – open this address and then choose “Add to Home screen”. It's right when the address ends in **`/einkaufsliste/app/`**. Otherwise you land on the Home Assistant start page, and without a connection it only says “No connection”. If ⚙️ → Offline app shows no address (no external https address or Nabu Casa set in HA): type your own external address and add `/einkaufsliste/app/`, e.g. `https://my-home.example/einkaufsliste/app/`.

**↩️ Back button:** goes back step by step inside the app (closes windows, one level up in the settings, ends shop mode). Only on the plain list does the app close. This also applies to the **HA card on the dashboard**: Back closes one window after the other before the page is left.

**📱 Quick menu (Android):** long-press the app icon → ✍️ Add · 🛍️ Shop mode · 📷 Scan – the app opens right at that spot. (iPhones don't offer this for web apps.)

**Needs a connection:** looking up new barcodes, product info, recipe links, new photos, backup.

**📷 Photos without a connection too:** while online, the offline app already stores the photos of all **open items** (up to 80). In a dead zone in the store they are still there. Checked off or removed from the list = the photo is deleted from the offline storage again.

**🔄 Sending while the app is closed:** on **Android with Chrome** the app sends remembered changes even when it's closed – Android wakes it up briefly once there's a connection again (Android decides exactly when; with strict battery saving it can take a while). **iPhones** can't do this; there it's sent the next time you open the app. Each app has its own queue: what the offline app remembered is only sent by the offline app.

**🔑 Logging in:** the app has its own small login window (username, password and – if enabled – the two-factor code). It uses the same official Home Assistant login as the normal login page: same users, same rights, same lockout after wrong attempts. If you use a special login (e.g. “trusted networks”), tap **“Log in with the Home Assistant page”** at the bottom.

**🔌 Behind a reverse proxy (Caddy, nginx …):** from outside the app only needs these three areas: `/einkaufsliste/*`, `/auth/*` and `/api/*` (strictly, for `/api/` the live connection `/api/websocket` is enough, plus `/api/einkaufsliste/pdf/*` for the PDF in the HA app). To be honest: with `/auth/` and `/api/websocket` reachable, the normal Home Assistant login is reachable from outside. Whoever logs in can do everything their user may do – not just the shopping list. Best use a separate user **without admin rights** with a strong password and keep `ip_ban_enabled` on.

Good to know: it needs an **https** address (e.g. Nabu Casa). If two people change the same thing at once, the last change wins. iPhones sometimes clear a web app's offline storage after weeks without use – just open it once with a connection.

</details>

---

## ⚙️ Settings (gear)

<details><summary>Stores, categories, recipes, catalogue, cleanup, security and all extras – <i>expand</i></summary>

The settings are a **list with groups** – **📋 My list · 🎛️ Extras · 💾 Data · 🩺 Health · 👁️ View · 📱 App & info** – and only **one level deep**. Windows (PIN, photo, barcode, scanner, edit card, share …) open as a **page inside the card** with ← at the top left; only cooking mode is full screen. No buttons (View, Guide, Log out) are shown at the bottom of such pages. When you leave the settings, all groups are closed the next time. At the very bottom of the first page you find **📖 Guide**. A **search field** at the very top finds rows by name or topic (“photo”, “mail”, “backup”, “sensor”). Each group is a **box** with a short preview of what's inside, and every row has a **coloured icon** – like the settings menu on your phone. The groups start **collapsed**: tap one to open it, the previous one closes (the search opens matching ones by itself). Simple on/off things (🛒😊 Mascot, 💳 Loyalty cards, 🧾 Purchase log, 📍 Automatic shop mode, 🏷️ Labels) have a **switch right in the row**; the row itself opens the explanation with the same switch at the top. Go back with the round **←** at the top. At the bottom there is the **📖 Settings guide** button; the guide for shopping and recipes is separate, up front (cart or “Guide” button).

| Row | What's inside |
|---|---|
| 🏪 **Stores** | A list, one store per row. Drag the **⠿** = order of the tabs (on a PC also tap ⠿ and press ↑ ↓). Tap = name, color, icon, 📍 zones (several, e.g. for several branches), 🔨 **Don't show under “All”** (e.g. DIY store: its items only appear in its own tab and don't make the daily list longer; together with “Clean-up → exclude stores” they stay open until the trip is worth it), 🏷️ store brands and 🗺️ **category order** (default: same everywhere – or its own, the way you walk through the store). Without an icon of its own the list uses the zone's icon (if it has one), otherwise 🛒. |
| 🗂️ **Categories** · 👥 **People** | Like stores: first the list (sort: drag the ⠿, add new ones below), then tap one = rename, colour, icon (just type “dog”, no “mdi:”), delete. The fields sit one below the other. |
| 👁️ **List view** (under 👁️ View) | At the very top **🏷️ Labels** (text under the icons, just for you; otherwise ⚙️ → View → Labels applies), then **font size**, **📂 Categories at start** (all open / all closed / as last time) and tick or untick: quantity, notes, for whom, who added/checked it, date, 🧹 day, store, recipe, photo, ⭐, ▥, offers, 💶 offer price next to 🏷️ (off by default), “was out”, ❌ “Wasn't there” button, ⇄ button, ✨ and category colour; plus **✔️ Done**: hide the section at the bottom completely or let it start folded (also in the offline app; each device remembers open/closed). In ⚙️ the **default for everyone**. Also: **font size** (Smaller / Standard / Larger) and **hiding** the input fields (What do I need, stores, categories, icon bar) and the store bar on top – for a calm list on a tablet. Everyone sets their **own view** at the very bottom with **“👁️ View”** (next to “📖 Guide”) – no gear or PIN (applies to your HA user on all devices). |
| 👨‍🍳 **Recipes** | Two tabs: **Recipes** (new, edit, delete) and **Recipe groups** (a list like the categories: tap a group = change name, colour, icon). The instructions have **one line per step** (with a photo); steps can be **moved** by dragging the **⠿** (or with ↑ ↓) – the photos move along. Above it the box **📅 Meal plan**: a switch “Reset planned recipes automatically” and the weekday (03:30, default Monday). Then all “📅 This week” recipes go back to “nothing”; 💭 wishes stay. Applies to everyone. · **👥 Number of people in cooking view:** change it under the ingredients (🥕) with − and +, the amounts are recalculated (start: the number last chosen when putting the recipe on the list). · **👨‍🍳 Cooking view:** first asks “For how many people?”, shows the steps on the left and the ingredients (recalculated) on the right, long texts scroll by themselves (swiping stops them), remembers step and number of people after a reload. **📺 Cook mode display:** its own card that shows in large type on a second screen (e.g. a Fire TV) what is being cooked (see below). **⏲️ Cooking timer:** keeps running in Home Assistant even if you switch apps; at the top of the cooking view **⏱️** opens the **timer window** (time from the step text as a default, quick choices, own name optional, list of all timers); event `einkaufsliste_timer_fertig` and sensor `sensor.einkaufsliste_kochtimer` for your own automations (e.g. an Alexa announcement). Everyone sees the timer chips; **only the person who started the timer gets the beep, vibration and message.** **⏰ Timer alert on the phone** (⚙️ → Extras → Timer alert, admins only, off by default): switch on the devices – when a timer is done, Home Assistant sends an alert itself, even when no card is open, without any automation of your own. Every device has a row with an icon and a switch that saves right away. With “📱 Only to whoever started the timer” it only goes to that person's phone (via their person in Home Assistant and its app device), no selection needed; the device list disappears. No phone (e.g. started on a Fire TV) = no alert. |
| 📦 **Products/catalog** | Everything the list knows: rename, category, default store, nicknames, photos, barcodes, learned typos, delete completely. The list first shows 80 products, **➕ 10 more** and **Show all** bring the rest (also for “Delete shopping list products”). Plus “Newly scanned” to check, 🔽 filters (no category, no photo, per store …) and **➕** (new product) and **▥** (by barcode: scan, confirm the name). The filter **🗓️ Not bought for 3 months** (last checked off, otherwise last added; nothing that is on the list or in a recipe) shows products to tidy up – delete them one by one or **all at once**. On a PC: click selects, ↑↓ browses, double-click/Enter edits – the same in **shopping list**, **recipes** and **deleted** (space checks off, Esc goes back, the ⚙️ PIN confirms with Enter). · **▥ Add barcode** (in the product: type the number – Enter confirms – or scan it; afterwards the list looks it up in the database) · **🔎 Search photo** (product without a barcode: search a photo by name at Open Food Facts, up to 4 to choose from) · **🗄️ Reload data** (product with a barcode: shows name, note, Nutri-Score and allergens from the database next to your data; you tick name, note and/or photo individually; if there is no photo, name and note are still applied, and the old name stays as a nickname) · **✏️ Own note** (the only note field you type yourself, also works for recipe ingredients and recipe items on the list, stays with the product, is never overwritten by the database; the 📝 note now comes only from the barcode and is shown below the name in the product, for viewing only; old, self-typed notes are shown as ✏️ automatically; in the catalogue the barcode note follows the name, otherwise the ✏️ one) · **🔄 Fetch everything again** (cloud icon at “All products”: you choose photo (preselected), name and/or note, then it goes through all products with a barcode one by one; your own photos and ✏️ Own note stay; short pauses, retries on errors, all barcodes are tried; at the end a report per product: adjusted, already the same, database knows nothing/unreachable, no photo) · **🔎 Search** finds by name, notes, nicknames, barcode number, category, store and learned typos · **🏷️ Nicknames** can also be entered when editing an item (long-press → Edit, several separated by commas) |
| 💾🩺 **Data & Health** | **📊 Statistics** (tabs Items, Stores, People, Months – see below) · **🩺 Repair notices:** if Grocy rejects the API key, Grocy cannot be reached or Marktguru or the recall warning deliver nothing right now, this also shows in Home Assistant under *Settings → System → Repairs* (disappears by itself once it works again) · **All good?** (finds broken entries; for each finding 🔧 Fix, ✏️ Change it myself and – where needed – a choice, or tick and repair everything at once) · **Import & backup** (lists from other apps – once or 🔁 automatically – in **collapsible boxes**, backup as .zip; file import and backup for admins) · **History** (who did what and when, “📈 Often not available”, hide with ✖) · **Cleanup** (on/off, day, time, minimum age) · **📊 Resources** (how much space data and photos take, plus the 📊 load display) |
| 🎛️📱 **Extras, App & info** | **🏷️ Offers** (Extras, see below) · **🎫 Guest link** (App & info, admins only, see below) · **Offline app** (your address with a copy button) · **Mascot** 🛒😊 (the switch applies to everyone; yawns in the morning 6–9, sleeps in the evening from 9 pm, wears the pumpkin from 2 weeks before to 1 week after Halloween) · **📍 Automatic shop mode** (the switch applies to all devices, also in the offline app; the location stays with each person: it only switches on when *your* phone enters the zone) · **💳 Loyalty cards** (the switch applies to everyone; scan (QR, **Aztec** or barcode), type or **photograph** Payback & co., “for everyone” or “only me”, shown big, also in shop mode; the format comes automatically from the scanner; a photo is stored only on your Home Assistant and does not help with “rolling codes” that keep changing) · **🧾 Purchase log** (the switch applies to everyone, see below) · **💶 Price history** (the switch applies to everyone, off by default, see below) · **Protection** (4–8 digit PIN for the gear; forgot it? Devices & services → Einkaufsliste → Configure → “Reset PIN”, admins only – honestly: protection against accidental changes, not a safe – details in “🔐 Honestly, about security” below). While the gear is unlocked, a 🔓 shows in the bar at the very top next to the version number – tap it to lock right away; in the last minute before the next PIN prompt it blinks red. The bar also shows a **greeting by time of day** with your first name (“☀️ Good morning, Marco”); if it is too long for the space it scrolls as a ticker; switch it off for yourself under 👁️ View · **Light / dark** (under 👁️ View, offline app only: automatic, light or dark) · **🛡️ Privacy** (what stays at home, what goes to the internet; admins switch “Privacy on” for all devices) · **🏷️ Labels** (short text under the icons, switch in ⚙️ → View, applies to everyone; even without the switch, **pressing and holding** an icon briefly shows its name) |
| 🆕 **What's new** | What changed in the current version. Also in the guide. In a **beta version** an extra box “🧪 You are in the beta …” at the top lists what is new in that beta. |
| 🙏 **Credits** | Version, who made it, links to GitHub and “Report a bug”. Also in the guide. |

<details><summary><b>🔐 Honestly, about security</b></summary>

- **The PIN only protects the user interface.** It keeps kids and slips away from the gear. On the server it is **not** enforced for non-admin users: anyone with a Home Assistant user who talks to the interface (API) directly can reach the settings without the PIN. Wrong guesses are slowed down: **after 5 wrong tries the PIN is locked for 60 seconds**. Still not a safe.
- **The email import trusts the sender address.** The “From” of an email is not authenticated and can be faked. So use a **dedicated mailbox** whose address nobody knows.
- **🔒 Privacy** (⚙️ → App & info → Privacy, admins only): no camera, no photos, no barcode scanner, no AI cooking – so no photos and no AI requests leave your Home Assistant. The barcode lookup and the 🔎 photo search at Open Food Facts, 🏷️ Offers, the ⚠️ recall warning and refreshing product data are blocked too (enforced on the server, not only in the card). Only the **recipe import from a link** is **not** blocked – it only runs when you start it yourself. What goes where is listed in ⚙️ → Privacy.

</details>

<details><summary><b>🧹 Cleanup, simply explained</b></summary>

On cleanup day everything that has been open for at least 7 days (adjustable) gets **checked off**. Example Sunday: added on Tuesday → only 5 days old on the first Sunday, stays → checked off on the second Sunday. Each item shows 🧹 with its date. Nothing is deleted. **On/off**, day, time and minimum age: in the card under **⚙️ → Cleanup** (applies to everyone). When it is off, the 🧹 date below the items disappears too. **🏬 Exclude stores:** in the “Automatic” section single stores can be switched off – their items stay open on cleanup (no 🧹 date, the tab shows “🏬 No automatic tidy-up here” at the bottom); “Check all” by hand still includes them. **📌 Pin items:** with the switch “📌 Allow pinning” (off by default), long-pressing an item shows **📌 Pin** – the item then stays forever, cleanup skips it and instead of the 🧹 date it only shows a 📌. Checking off by hand and “Check all” still work. Switch off = button gone and everything is cleaned up again, the pins are remembered. The page is made of **collapsible boxes** (Automatic · By hand · Delete list · Delete everything · Factory reset), only one is open at a time.

**🧽 Delete list (admins only):** under ⚙️ → Cleanup pick a store (or “All stores”), then **“Delete done items”** (only what is checked off) or **“Empty list”** (open and done – good on Sunday for the new week). A question with the number comes first. The **catalogue stays**: products still show up as suggestions while typing, photos, barcodes, notes and favourites stay. Cannot be undone.

**📊 Load display:** ⚙️ → “Resources” shows “📊 Load” at the bottom with changes per minute, packets sent and the size of one packet (also in the attributes of `sensor.einkaufsliste_gesundheit`).

**⚡ Less load:** many quick changes (e.g. ticking off several items in a row) are now bundled into **one** packet to cards and apps (at most every 0.3 seconds) instead of resending the whole list on every change. For load problems there is a diagnosis: the health sensor shows `aenderungen_gesamt`, `aenderungen_pro_minute`, `pakete_an_karten_gesamt` and `laufzeit_minuten` in its attributes. If `aenderungen_pro_minute` stays high, something keeps changing – please report it as an issue.

**🗂️ Own categories per store:** on a store's page (⚙️ → Stores) choose “All categories as everywhere” or “Own categories”. With “Own” you tick which categories exist in this store and can create a new one just for it. The list of that tab and the category picker then show only those; items from an unticked category show under “No category” there (the item's own category stays unchanged). Works together with the own category order.

**💣 Factory reset (admins only):** At the very bottom of ⚙️ → Cleanup, **“Factory reset – delete everything”** puts really everything back like a fresh install: list, catalogue, photos, stores, categories, people, recipes, loyalty cards, Grocy/to-do connections and all switches. Only the PIN stays. Two safety questions, **cannot be undone**.

**❓ Starting fresh after removing the integration:** Home Assistant does **not delete data** when you remove an integration – that is why everything (also products imported from Grocy) is still there after “remove, restart, reinstall”. Two ways: (1) use the **Factory reset** button before removing, or (2) after removing, delete the file `.storage/einkaufsliste.data` and the folder `einkaufsliste_fotos` in your config folder (stop or restart Home Assistant around it).

**🧹 Delete everything (admins only):** under ⚙️ → Cleanup, **“Delete catalogue & list completely”** deletes the shopping list and the whole catalogue with all photos, barcodes, nicknames, own notes, favourites and learned typos. Two safety questions, **cannot be undone** – make a backup first. Stores, categories, people, recipes, loyalty cards and settings stay.

</details>

<details><summary><b>📍 Nearest store first</b></summary>

**Easiest without a zone:** in ⚙️ → Stores → tap the store → “📍 Place & contact” enter the **address** (for branches, each branch). When saving, Home Assistant looks up once at OpenStreetMap where it is (only the store address is sent, nothing at all with privacy on). If you are closer than the **radius** (default 50 m, adjustable, applies to all), it counts as “in the store”. A line below the address shows “✅ found” or “⚠️ address not found”. **Or with a zone:** Create a **zone** per store (Settings → Areas, labels & zones → Zones) and pick it in ⚙️ → Stores → tap the store → 📍. Several branches? Just pick several zones for the same store. Whoever shares their location via the companion app lands on the right tab in the store. If **⚙️ → Extras → Store mode automatic** is on, store mode switches on by itself in the store and off again when you leave (even after the app was reloaded). Store mode also locks the screen rotation as it was at the start (portrait or landscape), as far as phone and browser allow it (usually full screen or an installed app, not on the iPhone).

</details>

<details><summary><b>🗣️ Alexa & other lists</b></summary>

The shopping list can **empty another Home Assistant to-do list automatically**: everything that lands there moves over right away and is deleted there.

1. Set up the **“Alexa Devices”** integration in Home Assistant. The Alexa shopping list then shows up as a to-do list in HA.
2. In the card: **⚙️ → Data → Import & backup → From other apps → 🔁 Bring over automatically**, pick the Alexa list (and a store if you like), **Turn on**. 🔒 Only admins can turn it on or change it.
3. From now on: “Alexa, add milk to my shopping list” → milk is on the list, with “🔁 Alexa” as the one who added it.
4. **Pick how lists are matched:**
   - 🗑️ **Fetch & delete there** – Alexa is just the mailbox.
   - 🔗 **Keep on both** – on both lists; checking off (or removing in Alexa) happens on both sides.
   - 🔄 **Full sync** – like 🔗, and everything you add in the shopping list also goes to Alexa (“Milk (2 L)” – Alexa doesn't know stores, notes or photos). Then “Alexa, what's on my shopping list?” reads it all out. **Several lists with a store** (e.g. Bring! Lidl, Bring! Aldi): each one only gets the items of **its** store. A list without a store (“Anywhere”) gets the “Anywhere” items and everything from stores without their own list. Move an item to another store and it moves over there too.

   Honestly: if you rename something in Alexa, the list can't match it reliably – it may become a new entry.

This works with any to-do list in HA (Google Tasks, Bring!, Todoist, the HA shopping list …). Honestly: “Hey Google, …” writes to Google Keep, which has no official Home Assistant connection – so it doesn't work that way with Google.

</details>

<details><summary><b>🥫 Fetch products from Grocy</b></summary>

Using Grocy? You can bring your products into the catalogue: **⚙️ → Data → Import & backup → Grocy**. Type the address (e.g. `http://192.168.1.20:9283`) and the **API key** (in Grocy: user → *Manage API keys*), **Fetch products**, untick what should stay out in the preview, **Import**. What comes over: **name**, **barcodes** (only real digit barcodes) and the **product group** (becomes the category, created if you like). Stock, shelf life and locations stay out, and whatever already exists here is not overwritten. For the one-time fetch the key is **not stored**. 🔒 Admins only; Home Assistant must be able to reach Grocy.

**🔄 Continuous sync** (same tab, below): two parts, **each on or off on its own** – or both:
- 🛒 **Shopping list** (every 3 minutes): *Fetch & delete there* (the Grocy list stays empty, everything lands with you), *Keep on both* (what you tick off here disappears in Grocy; what is gone in Grocy gets ticked off here) or *Full sync* (your open items also go to Grocy). Shop and Grocy list number selectable.
- 📦 **New products** (every 1–24 hours): new Grocy products land in the catalogue by themselves – nothing is overwritten or deleted.

For this the API key is kept on the server (never on phones, never in backups). “Remove connection” deletes it again. *Note: so far built against Grocy's API description only, not a real Grocy – feedback welcome.*

</details>

<details><summary><b>📄 Catalogue from CSV</b></summary>

**⚙️ → Import & backup → From other apps → 📄 Catalogue from CSV or list** (admins only): a CSV or text file (or pasted lines) becomes **products in the catalogue** – not items on the shopping list. Columns `Name; Category; Barcode; Note`, with or without a header row (any order if there is a header). Separator `;` `,` or tab. The card tells you how many products it recognised before importing. Whatever already exists is not overwritten.

</details>

<details><summary><b>🤖 “What can I cook?” (with AI)</b></summary>

**⚙️ → Extras → AI cooking** (admin only, **off** by default): choose an **AI assistant from Home Assistant** (e.g. OpenAI, Google, Anthropic or local Ollama) and switch it on or off with **Turn on / Turn off** (the assistant stays remembered). Two fields (admin only) remember **“Always at home”** (salt, oil, flour … goes with every request) and **“Never suggest”** (allergies, dislikes); do not enter names of people. Then **Recipes** shows the button “What can I cook?” at the top left, next to the cooking times. Type ingredients – also things that are not in the catalogue – and optionally include the open items of the list. “👥 For … people” sets the number of people, and while typing you get catalogue suggestions (at most 2). For every suggestion: **Missing items to the list** or **Save as recipe**; tapping an ingredient moves it between “You have” and “Missing”. 🔒 The **ingredient names** go to the chosen assistant (cloud: over the internet, local: stays at home); with **Privacy** switched on nothing is sent. AI answers can be wrong. *Not tried against a real AI assistant yet – only tested with a stand-in.*

**📖 Suggest a recipe:** In the chef-hat view there is a book-with-plus button next to “AI cooking”. Anyone in the family can suggest a recipe there (name, ingredients, oven & co., steps, photo). With **“📷 Recipe from photos”** a photographed recipe (even several pages) is read right away: name, ingredients, steps and oven land in the fields and can still be edited before sending. Suggestions wait in ⚙️ → Recipes → “Waiting for OK”; whoever knows the PIN looks at them and accepts or rejects. While something is waiting, an **🟠 dot with a number** on the chef hat shows how many suggestions and change requests are open; it only shows the count, tapping opens the chef hat as usual (only visible where the card may open the cog, so not with `show_settings: false`). Rejected suggestions disappear after a day or via ✖ in the settings. **🔍 Zoom photos:** two fingers or double-tap, then drag with one finger.

**📤 Print & share:** Below the list there is a small line “Print & share”. First choose **🖨️ Print** or **📱 QR code for a phone**, then the store. Admins also see **🎫 Guest link** there (from 2.76.29): it only works with the **settings PIN** – enter the PIN first, then pick duration, guest PIN and store as under ⚙️ → Guest link (the open store is preselected). Without a settings PIN the button stays locked. Print shows the preview and prints it or saves it as PDF: with tick boxes, sorted by store and category, with date, time and name. For **one** store the top also shows its **address and opening hours** (with branches, every branch). **📄 PDF file:** next to “Print” there is a **PDF file** button. The card then builds the list itself as a real PDF (no internet, no third-party tools). On **iPhone and iPad** it is called **“Print / share PDF”** and is the only way there, because Apple does not let web pages print directly: the share sheet opens with “Print” (AirPrint), “Save to Files” and so on. In the **HA app** Home Assistant keeps the PDF for 10 minutes under a random link, the app opens it in the browser, and you go on from there via Share. On a Mac or PC the PDF is downloaded. Emojis are left out of the PDF, everything else is in. It tries to fit on one A4 page (two columns from 20 items). The QR code holds the list as plain text: another phone points its camera at it and sees it, no app and no login. **All** items are always included; long lists (roughly from 30 items) get several codes “Part 1 of 2” …, which you scan one after the other. **🏬 Branches:** if a store has branches, the button in ⚙️ → Stores is called “🏬 Edit branches”. Each branch has a block there with name, 📍 address, 📞 phone and its times; website and tips in the profile apply to all branches. Without branches everything stays as before (times, address and profile with the store). **📂 Collapse categories:** tap the header of a category in the list to collapse it (the count stays visible), tap again to expand it. How they look when opened you choose under ⚙️ → List view → **📂 Categories at start** (or just for you under 👁️ View): **All open** (default), **All closed** or **As last time** (each device remembers what was expanded and collapsed). Works in the card, the offline app and shop mode. **🔁 Rename with consequences:** if you rename an item on the list, the catalogue, history, photo, barcode and favourite follow. If the product is also in a recipe, in the favourites or at another store, the card asks “🔁 Rename everywhere” or “✏️ Only here”. **🧠 Categories learn:** a product staying in its new category after you move it is nothing new. New: if you move **two** products with the same word (e.g. “Tofu natur” and “Tofu Basilikum”) into the same category, new products with that word land there too (“Räuchertofu”). **🧘 Calm mode:** under 👁️ View (just for you): muted colours, no animations, no scrolling text. **⌨️ Keyboard:** on a PC, open the opening hours by selecting the tab and pressing **i** (or Shift+Enter). In that window and in questions, **Tab** stays inside the window, **Enter** presses (the ℹ️ too), **Esc** closes, ↑↓ moves between the answers. **▥ Scanning in the store:** In store mode the scanner also checks off without a location zone (chosen tab and “anywhere”, under “All” the whole list; ambiguous hits are not checked off on a guess).

**📄 View & print a recipe** (from 2.76.28): under every recipe the first icon is **“View”**: the whole recipe on one page, exactly as it gets printed (photo, servings, time, nutrition, source, ingredients in two columns, numbered steps with oven & co.). The **“Print & share”** button (sheet with arrow) opens the window with **🖨️ Print / save as PDF** first, then WhatsApp, share and copy. The sheet fits one A4 page by itself: if a recipe is too long, the font gets smaller (down to 60 %), so you don't have to scale to 75 % by hand. Before: the share window of a recipe has “Print / save as PDF” – with a preview like “Print list”. When sharing, the times of Oven & Co. appear right at the step they belong to.

</details>

<details><summary><b>⏲️ Timer ticker (own card)</b></summary>

The integration brings a second, small card: **`custom:einkaufsliste-timer-ticker`**. It shows the running cooking timers as an endless ticker (“+++ ⏲️ Lasagne: 12 min left · done 7:42 pm +++ …” – the minutes count down quietly), for example on a kitchen dashboard, with a coloured frame (teal) and a chef hat on each side. When a timer is finished it says “⏰ … DONE!”, the frame and chef hats turn red and pulse – until the timer is dismissed in the app (otherwise it disappears by itself after 1 hour). Without a timer the card is invisible. The card editor offers: sensor (default `sensor.einkaufsliste_kochtimer`), “Hide when no timer”, speed, language and “Dismiss finished timers by tapping” (off by default) and “🍟 Also show the air fryer (Airfryer Control)” (on by default).

**🍟 With air fryer:** if the [Airfryer Control](https://github.com/misterm2310/airfryer-control) integration is installed, the air fryer zones are added **after the cooking timers** – otherwise everything stays as above. Texts: “🍟 Air fryer Zone 1 (Fries): 12 min left · done 18:05”, “🍟 Air fryer Zone 1 (Fries): start at 18:12 → done at 18:30” (🕒 “Done at” set in Airfryer Control; at start time an orange “⏰ … START NOW – done at 18:30”), “😴 … program dropped – send again” (the fryer threw away a program nobody started), “… preheating”, “… cooking”, “… waiting for start”, “… waiting for sync start”, “… DONE!” (red like a finished timer), “↕️ Air fryer Zone 1 (fries): SHAKE NOW!” and “⏰ Air fryer Zone 2: Forgot to press start? (waiting 7 min)”. The content (“fries”) is shown in brackets when it is entered in Airfryer Control. On shake and forgotten start the **frame blinks orange** with ↕️ arrows instead of chef hats (red = done wins). The ticker **follows the clock**: when the text changes it does not jump back to the start – nice on a Fire TV.

```yaml
type: custom:einkaufsliste-timer-ticker
entity: sensor.einkaufsliste_kochtimer
airfryer: true   # false = cooking timers only, even with Airfryer Control installed
```

</details>

<details><summary><b>📺 Cook mode display (own card, e.g. a TV in the kitchen)</b></summary>

The third card of the integration: **`custom:einkaufsliste-kochmodus`**. You cook as usual on your phone or tablet (Recipes → 🔥 Cook), and a second screen (e.g. a Fire TV in the kitchen) shows it in large type: **recipe name, step X of Y with a progress bar, the step text, “Next: …”, the ingredients for your number of people, the orange oven &amp; co. info, the note from last time, the 📷 photo for the step (if there is one, it scrolls along with the text) and the running cooking timers** (“8 min left · done 6:30 pm” – the minutes count down quietly). When you swipe to the next step on the phone, the display follows. When you close cook mode it says “Nothing is cooking right now” (or the card disappears if “Hide when nothing is cooking” is on). If the phone is just left lying around, the display switches off by itself after 6 hours without a new step. With several recipes at once it shows the one that is in front on the phone.

The card has no buttons, only redraws when something changes, and the scrolling of long texts is a simple CSS animation – good for weak devices like the Fire TV. Card editor: sensor (default `sensor.einkaufsliste_kochmodus`), timer sensor, hide, show ingredients / next step / cooking timers / step photo, font size, “Fit to the screen” (on by default: the card reaches down to the bottom edge of the screen, for long steps the font gets a little smaller, to 75 % at most; long words are hyphenated), “Margin all around” (0–80 pixels, default 0 – make it bigger if the TV cuts something off at the edges), “Long texts scroll by themselves” (on by default: if it still does not fit, step and ingredients scroll slowly down and back up, like on the phone – no scrolling needed on the TV) and language.

```yaml
type: custom:einkaufsliste-kochmodus
font_size: 34
margin: 20   # optional: margin against cut-off edges on a TV
```

It comes with the sensor **`sensor.einkaufsliste_kochmodus`**: state = name of the recipe being cooked, otherwise `aus` (off). Attributes: `schritt` (step), `schritte` (steps), `text`, `naechster` (next), `personen` (people), `rezept_id`, `zutaten` (ingredients), `erledigt` (numbers of the ingredients already crossed off), `geraete` (oven &amp; co.), `notiz` (note), `foto_schluessel` (step photo), `von` (by), `seit` (since). Use it for an automation such as “turn on the kitchen Fire TV as soon as someone is cooking” (trigger: state is no longer `aus`). Nothing is stored, and the other cards receive no extra data because of it.

</details>

<details><summary><b>📝 Note templates</b></summary>

**⚙️ → Extras → Note templates**: small buttons under the ✏️ Own note field (“Organic”, “lactose-free”, “large pack” …). They only appear once you type the first letter and show only the matching ones; a tap replaces what you typed with the template. You maintain the texts yourself, for all devices.

</details>

<details><summary><b>🗣️ Siri / Shortcuts (iPhone)</b></summary>

In the Shortcuts app create a new shortcut, choose the Home Assistant app’s **“Call service”** action, service `einkaufsliste.add_item`, data `name: Milk` (set the name to “Ask each time”). Named “Shopping”, “Hey Siri, Shopping” is enough. To tick off use `einkaufsliste.check_item`. *Not tested on an iPhone; action names can differ slightly depending on the app version.*

</details>

<details><summary><b>📊 Statistics</b></summary>

**⚙️ → Data → Statistics** shows your shopping in numbers, in four tabs: **Items** (the 10 bought most), **Stores** (how often bought there – with the 🧾 purchase log on, also the total in € and the number of trips), **People** (who checks off, who adds) and **Months** (bars for the last 12 months, with the log also € per month). It uses the counters of the 🎁 year in review (this and last year together) – only numbers, nothing leaves your Home Assistant. If the year in review is off, nothing new is counted. “Who shops” counts from this version on.

</details>

<details><summary><b>🎫 Guest link for neighbours &amp; babysitters</b></summary>

In **⚙️ → App & info → Guest link** or below the list under **📤 Print & share → 🎫 Guest link** (there only with the settings PIN) you (admins only) create a link for someone **without a Home Assistant account**:

1. Choose a **PIN** for the guest (4–8 digits, not the settings PIN), the **duration** (2, 6, 12 or 24 hours) and optionally **one store** (then only its items + “Anywhere”).
2. **Create guest link** → **Copy link** or **Share**. The link is shown **only once**. Best tell the PIN separately (call, separate message).
3. The guest opens the link, types the PIN and sees **only the open items** (name, quantity, note). Tap = checked off, tap again = back. The list refreshes every 30 seconds. The history shows “Guest” 🎫.

**What the guest cannot do:** add, delete or change anything, no settings, recipes, people, photos, loyalty cards – and no Home Assistant. The guest page talks to one single address of the integration only.

**Security:** the key sits behind the `#` in the link – browsers never send this part, so it ends up in no server or proxy log. Key and PIN are stored only as a hash. After **5 wrong PINs** there is a 15-minute pause, after **25** the link is locked. Wrong attempts count like a wrong Home Assistant login (with IP ban switched on the address gets banned). **🔒 Lock now** or a **new link** makes the old one invalid at once; after expiry it is gone by itself. On the go the guest needs your **external address** (e.g. Nabu Casa). Behind a reverse proxy the known rules `/einkaufsliste/*` and `/api/einkaufsliste/*` are enough.

</details>

<details><summary><b>🎁 Your year in shopping</b></summary>

In **⚙️ → App & info → Your year in shopping** (switch applies to everyone, **on** by default) you get the look back at the year: how many items were **bought** and **added**, the **5 most frequent products**, **who adds the most** (🥇🥈🥉), the **favourite store** and the **busiest month** with twelve small bars. Only **numbers** are counted (per product, person, store and month); nothing leaves your Home Assistant. Counting starts **the day it was added** – there is nothing for earlier. The numbers are **approximate**: ↩️ undo and deleting do not count back. The log itself still keeps only 90 days; the counters are independent of it. With several years, year buttons appear at the top. Only admins can flip the switch and **delete counters**. Offline the app shows the last loaded state.

</details>

<details><summary><b>🧾 Purchase log</b></summary>

Turn it on in **⚙️ → Extras → Purchase log** (applies to everyone, **off** by default). A **🧾 button** then appears at the top of the card (and one in the history). **➕ Add:** after shopping, enter store, amount and date – the list fills in **who** and **when**. **📊 Overview:** in total, **per store** and **per month**, with filters for **person**, **store** and **date** (quick buttons *This month / Last month / All*). Independent of the lists – the amount is entered by hand or read from a **receipt**: **📷 Read receipt** (photo) or **📄 Read PDF** (digital receipt as PDF). The card suggests **store, date and total**, you check and save; the PDF stays on the device. Up to 4 pages are joined into one long receipt picture. A PDF that is only an image is not read – photograph the receipt instead. Tested only with self-made sample receipts, so with real receipts the recognition can be off (hence the check). Everyone in the family sees everything; entered wrong → ✖. **🎉 Ask automatically (option):** in the same box you can switch on that the Add dialog opens by itself as soon as everything on the list is checked off (store already selected, applies to everyone). Turning it off only hides the display, the entries stay saved.

</details>

<details><summary><b>💶 Price history</b></summary>

Turn it on in **⚙️ → Extras → Price history** (applies to everyone, **off** by default – then none of it shows). When it is on, a small **price field** appears at the bottom for a moment when you **tick an item**: type the price and OK – or ✕ or just carry on, then it goes away by itself. The item then shows the **last price paid** (💶, first the one from the item's or tab's store). Tapping it opens the **history**: per store with date, who paid and ▲▼ compared to last time; there you can **add** or **delete** prices. The price belongs to the **product (name + note) and store**, not to the list entry – when the item comes back on the list, it is still there. At most 30 prices per product. Offline (offline app) the price is kept and sent later. Switching off only hides it, the prices stay stored.

</details>

<details><summary><b>🏷️ Offers from the flyers (unofficial)</b></summary>

Turn it on in **⚙️ → Extras → Offers** (admins only): postal code, only certain stores if you like, how often to check (every 3–24 hours). If something on your list is on offer right now, the item gets a **🏷️ button at the far right of the row** (well away from the quantity, so you do not hit it by mistake; hidden in **store mode**) – tap or long-press → **Offers** shows store, price, old price and how long it's valid. **🛒 Buy here** creates the offer item at that store – with the offer's name and “🏷️ 1.19 € until Sat” in its **own field** (not in the note; “from Mon” if it starts later) – and checks off the original product. Items from offers are gone completely when checked off. When the offer ends, an item created by it is deleted 1 day later and your original product goes back on the list (offer on your own product: only the offer goes away) (store not on your list yet: add it or use “Anywhere”).

**🔀 Similar offers:** if there is no offer for exactly an item's name (barcode names are very precise, e.g. “UHT milk” or “Strawberry Max Balance”), the list splits the name into words (without numbers, quantities and filler words), searches them one by one and scores the hits by matched words; brand, product type from the database (only if it knows it), nicknames and your category help. At most 4 hits, marked **🔀** “Similar”. If there is one for exactly that item, only that is shown. A **red broom** on an item shows from one working day (Mon–Fri) before the automatic check-off that it's about to happen.

**💶 Price at the 🏷️:** hover the mouse over the 🏷️ to see the cheapest offer, e.g. “Lidl: €0.99 (instead of €1.99) · until Sat 14.11. · +2 more” (the regular price only if it was reported). Phones, tablets and Fire TV have no hover – there, turn on **“💶 Offer price next to 🏷️”** under ⚙️ → List view, and “from €0.99” sits right next to the tag (off by default).

**Searching offers:** type the product at the top (e.g. “coffee”) → below the suggestions **🏷️ Show offers for “coffee”** → **➕ Add to list**. When an offer expires the item stays – only the offer price disappears, and **⌛ Offer over** shows for 1 day.

⚠️ **Honestly:** the offers come from **Marktguru**, but **unofficially** – without any agreement with Marktguru. The shopping list simply opens the Marktguru website the way your browser does (there's no access key in the code). This can **stop working at any time without warning**; then ⚙️ says “unavailable right now” and the list keeps running normally. Only the names of open items and your postal code are looked up. It's **off** by default.

🌍 **Store in the neighbouring country (border region Germany/Austria):** if you also shop on the other side of the border (e.g. live in Vorarlberg, shop at Kaufland in Lindau), set **🌍 Country** to `DE` or `AT` and enter the **📍 address** with postcode on the store or branch. The list then **also** searches marktguru.de or marktguru.at for this store – with the postcode from the address. This only applies to stores whose country differs from the Home Assistant country; all others stay with your postcode. The status line in ⚙️ → Offers then shows “🌍 Also across the border: Kaufland (DE 88131)”. This second search costs one more request per item, so it only runs when such a store exists.

📬 **Other countries or your own sources:** with the action `einkaufsliste.angebote_melden` your own automation sends offers to the list (see 🤖 For automations).

</details>

<details><summary><b>⚠️ Recall warning</b></summary>

Turn it on in **⚙️ → Extras → Recall warning** (admins only). Every 6 hours the list fetches the **official warnings** from [lebensmittelwarnung.de](https://www.lebensmittelwarnung.de/) (German federal and state authorities) and compares them with everything you **checked off in the last 30 days**. If something matches, you get a **Home Assistant notification** (“⚠️ Einkaufsliste: Rückruf prüfen”) with a link to the warning, the match is listed in ⚙️ (dismiss it with ✔), and the event `einkaufsliste_rueckruf` (with `title`, `link`, `date`, `products`, `brand`) is there for your own automations, e.g. a phone message. Each warning is reported only once. In the list the item gets a **red ❗** to the left of the offer icon (tap it to open the warning). A match **disappears on its own** when your purchase is more than 30 days ago or the warning is older than 60 days. **🏷️ Brand check:** if the item has a note (e.g. “Milsani”), the list checks whether exactly this brand is in the warning: then it says “⚠️ Your brand is in the warning” (`brand: match`), otherwise “maybe a different brand” (`brand: other`, the ❗ turns orange). Without a note `brand` stays empty. **What's covered:** lebensmittelwarnung.de reports not only food but also **cosmetics, toys, dishes and clothing**. There is sadly no open source for **pet food**, so that is missing.

⚠️ **To be honest:** matching is by **name** only – “Kaffee” matches every coffee warning. That's why it says “please check”: whether your pack is really affected (brand, batch, best-before date) is in the link. Only the feed is fetched (like opening the web page) – no items, no names, no postcode; the comparison happens in your Home Assistant. The notification for a match is visible to all Home Assistant users. With 🔒 Privacy nothing is fetched. The warnings are German only. It is **off** by default.

</details>

<details><summary><b>📧 Onto the list by email</b></summary>

1. Create a **separate email address** just for the shopping list and set up the **“IMAP”** integration in Home Assistant with it.
2. In the card: **⚙️ → Data → Import & backup → 📧 Email**: pick the mailbox, a store if you like, what happens to the email afterwards (📬 leave · 👁️ mark as read · 🗑️ delete), enter the **allowed senders** (at least one), **Turn on**. 🔒 Admins only.
3. Send an email to that address – **one item per line** (“milk”, “6 eggs” …). Several in one line work too: “milk, butter, bread”. Greetings (“Hi …”, “Best regards”), signatures, quotes, “Sent from my iPhone” and whole sentences are skipped, quantities are recognized. If the email arrives without line breaks (some phone mail apps), the list fetches it again properly from the mailbox. The history shows 📧.
4. **Send the store along:** a store in the **subject** (“Aldi”, “Shopping at Aldi”) puts everything there. Or use a **heading** in the email: `Aldi:` – the things below – then `DM:` … Also in one line: `Netto: milk, bread`. Unknown names go to the chosen store.

Honestly: senders can be faked – so use an address that isn't public. Depending on the mailbox it takes a few seconds to minutes until an email arrives. Only emails that actually put something on the list are marked as read or deleted – others stay. With Gmail, “delete” may mean “archive” depending on your settings.

</details>

</details>

---

## 🎛️ Card options

<details><summary>What you can set in the card's YAML – <i>expand</i></summary>

Everything works in the visual editor. For YAML fans:

| Option | Default | What it does |
|---|---|---|
| `store` | `all` | `all` = all stores with tabs, or one store only |
| `show_title` | `true` | `false` hides the cart icon (guide) at the top – the mascot 🛒😊 is hidden too |
| `show_added_by` | `true` | show who added an item |
| `added_by_style` | `name` | `name`, `first` or `initials` |
| `show_checked` | `true` | show the “Done” section (this card only; for all devices and the offline app: 👁️ View → Done) |
| `show_dates` | `true` | show “since Tue” and the 🧹 date |
| `show_recipes` | `true` | show the chef's hat |
| `show_settings` | `true` | show the gear (e.g. off for a kids' tablet) |
| `compact` | `false` | smaller rows without extra info |
| `auto_store` | `true` | jump to the store you are at (if several stores are in range, e.g. Aldi and dm in the same building, the card asks at the top “📍 Which store are you in?”; the choice stays until you leave the place and is remembered per place on the device: what you usually pick there is pre-selected next time 🧠) |
| `language` | `auto` | `auto` = like Home Assistant, `de` or `en` |

</details>

---

## 🤖 For automations

<details><summary>Sensors, events, services and ready-made examples – <i>expand</i></summary>

| Entity | What it shows |
|---|---|
| `sensor.einkaufsliste_offene_artikel` | all open items (attributes per store, items, checked, next cleanup) |
| `sensor.einkaufsliste_<store>` | one sensor **per store**: open items there, attribute `artikel` (text) and `angebote` (only items with a current offer: `artikel`, `preis`, `ab`, `bis`, `haendler`, `waehrung`, for reported offers with a link also `link` – handy for your own scripts) |
| `binary_sensor.einkaufsliste_etwas_zu_kaufen` (English HA: `…_something_to_buy`) | on as soon as anything is open |
| `binary_sensor.einkaufsliste_<store>_offen` | **per store**: on while it is open according to its opening hours (with branches: as soon as one is open; public holidays count too – depending on the store’s “🎌 Holidays” setting). Without opening hours it is “unknown”. Attributes `offen_bis` (open until), `oeffnet` (opens, e.g. “Montag 08:00”), `feiertag` (holiday), with branches `filialen`. Recalculated every minute – e.g. “remind me when Aldi closes in 30 minutes” |
| `sensor.einkaufsliste_zuletzt_eingetragen` (English HA: `…_last_added`) | last added item with `von` (who), `wann` (when), `geschaeft` (store) |
| `sensor.einkaufsliste_zuletzt_gekauft` (English HA: `…_last_bought`) | last checked-off item with `von`, `wann`, `geschaeft`, `menge` (tidy-up does not count as a purchase) |
| `sensor.einkaufsliste_rezepte` (English HA: `…_recipes`) | 👨‍🍳 **all recipes** from the chef's hat: state = number, attribute `rezepte` (all names A–Z) and `diese_woche` (only the ones marked 📅 this week), plus `gruppen` = recipe group per name, e.g. `{"Fanta Kuchen": "kuchen"}` (only recipes with a group; group ids like `fisch`, `fleisch`, `kuchen` or your own). Recipe suggestions still waiting for an OK do not count. Ideal for filling an `input_select` (e.g. a dinner choice) via an automation with `input_select.set_options` |

| Action | What happens |
|---|---|
| `einkaufsliste.add_item` | puts an item on the list (`name`, optional `store`, `category`, `quantity`, `note`, `for_whom`, `added_by`, `not_in` = list of stores for “🚫 Not at …”, only for Anywhere items); with `create_missing: true` a missing store/category is created (otherwise an error – typo protection) |
| `einkaufsliste.get_items` | 📋 reads the list, changes nothing (`status`: `open` · `checked` · `history`, optional `store`). Response: `count` and `items` with name, store, category, quantity, note, for whom, when added/checked; with `history` also `count` (how often bought) and `last_bought` |
| `einkaufsliste.update_item` | ✏️ changes an item (`name`, optional `store` to find it), only the given fields: `quantity`, `note`, `for_whom`, `category`, `new_name`, `new_store` (empty text = clear). It keeps its place in the list |
| `einkaufsliste.add_store` | 🏪 creates a store (`name`, optional `icon`, `color`) – if the name already exists, nothing happens (response `created: false`) |
| `einkaufsliste.add_category` | 🗂️ creates a category (`name`, optional `icon`, `color`) – if the name already exists, nothing happens |
| `einkaufsliste.add_recipe` | puts all ingredients of a recipe on the list (`name`) |
| `einkaufsliste.create_recipe` | 🍳 creates a **new recipe** in the chef's hat (from 2.76.33): `name`, `ingredients` (one per line, e.g. “200 g flour”, or comma separated), `steps`, `servings`, `group` (group name, e.g. “Fish”), `image` (image link) – or simply `url` = recipe link, then everything is read from the page (your own fields win). Response: `recipe_id`, `name`, `ingredients` (count), `photo`. If the name already exists, you get an error |
| `einkaufsliste.get_recipes` | 📖 **reads recipes** (from 2.76.33), changes nothing: optional `name` (recipe name or part of it, e.g. “salmon”; if a name matches exactly, only that recipe comes back) and `week: true` (only “📅 This week”). Response: `count` and `recipes` – per recipe `name`, `servings`, `minutes`, `group`, `ingredients` (each `name`, `quantity`, `note`, `text`), `ingredients_text` (one ingredient per line), `steps` (text) and `step_list` (single steps), `source` (original link) and `image` (link to the recipe photo, valid for **one hour**, empty without a photo; `image_url` = the same link with the server address, if HA knows its address) |
| `einkaufsliste.check_item` | checks an item off (`name`, optional `store`) |
| `einkaufsliste.remove_item` | deletes an item (`name`, optional `store`; with `all: true` every item with that name instead of only the first) |
| `einkaufsliste.cleanup` | cleans up now; `force: true` checks off everything |
| `einkaufsliste.angebote_melden` | 📬 send your own offers to the list (e.g. Switzerland, see below) |

Events: `einkaufsliste_item_added`, `einkaufsliste_item_bought` (when an item is checked off – one event per item, with `name`, `quantity`, `note`, `for_whom`, `store`, `category`, `recipe`, `added_by`, `bought_by`; ideal for your own automation that writes the item into an inventory; with 🧺 **Partly bought** `quantity` holds the amount bought), `einkaufsliste_cleanup`, `einkaufsliste_rueckruf` (⚠️ recall warning matches a purchase: `title`, `link`, `date`, `products`, `brand`).

```yaml
# Example: message when you arrive at Aldi and something is on the list there
triggers:
  - trigger: zone
    entity_id: person.anna
    zone: zone.aldi
    event: enter
conditions:
  - condition: numeric_state
    entity_id: sensor.einkaufsliste_aldi
    above: 0
actions:
  - action: notify.mobile_app_annas_phone
    data:
      message: "🛒 There are {{ states('sensor.einkaufsliste_aldi') }} things on the list at Aldi"
```

```yaml
# Example: Assist / AI asks “What is on the Aldi list?” – get_items only reads, changes nothing
actions:
  - action: einkaufsliste.get_items
    data:
      status: open      # open = still to buy · checked = checked off · history = bought before (with count)
      store: Aldi
    response_variable: liste
  - action: notify.mobile_app_annas_handy
    data:
      message: "{{ liste['items'] | map(attribute='name') | join(', ') }}"
```

```yaml
# Example: create a new recipe from an automation or a voice assistant
actions:
  - action: einkaufsliste.create_recipe
    data:
      name: Oven salmon
      ingredients: |
        400 g salmon
        500 g potatoes
        1 lemon
      steps: |
        Preheat the oven to 200 °C.
        Put everything on the tray and bake for 20 minutes.
      servings: 2
      group: Fish
    response_variable: rezept   # rezept.recipe_id = the new recipe ID
```

```yaml
# Example: a voice assistant reads out a recipe (get_recipes only reads, changes nothing)
actions:
  - action: einkaufsliste.get_recipes
    data:
      name: Salmon       # leave empty = all recipes · week: true = only “This week”
    response_variable: rezepte
  - action: tts.speak
    target:
      entity_id: tts.home_assistant_cloud
    data:
      media_player_entity_id: media_player.kitchen
      message: >-
        {% set r = rezepte.recipes[0] %}
        {{ r.name }} for {{ r.servings }}. You need: {{ r.ingredients | map(attribute='text') | join(', ') }}.
        {{ r.step_list | join(' ') }}
# Image in a tablet pop-up: {{ rezepte.recipes[0].image }} (link valid for one hour)
```

<details><summary><b>📬 Report your own offers (e.g. for Switzerland)</b></summary>

🇨🇭 **SwissGroceries** by rudiratlos fetches Swiss deals (e.g. Denner, Coop, Migros) and reports them via `einkaufsliste.angebote_melden`: [github.com/rudiratlos/swissgroceries-appdaemon](https://github.com/rudiratlos/swissgroceries-appdaemon). The extension is not mine – please ask questions there.

The 🏷️ offers from Marktguru only exist for Germany and Austria. If you have **your own source** (AppDaemon script, REST sensor, scraper …), it sends its hits to the list with the action **`einkaufsliste.angebote_melden`**. The card then shows them just like the Marktguru offers: **🏷️** at the matching item, price, regular price struck through, “valid until” and **🛒 Buy here**. At the bottom of the list it says “📬 Reported by your own automation”.

- **Per offer:** `name` (required – the item on your list; quantity and note may be included, e.g. “1 bag apples · Pink Lady” matches “apples”), `price` (required), optional `store`, `title` (product name in the offer), `regular_price`, `valid_from`, `valid_until`, `description`, `currency` (e.g. `CHF`, without = €), `country` (country of the offer, e.g. `CH`), `url` (link to the product page, `https://` only – the offer window then shows **🔗 To the offer**, and after “🛒 Buy here” a small 🔗 stays at the item).
- **`source`** (e.g. `denner`): each source has its own offers. Default **`replace: true`** = the new report replaces the old one of this source. Empty list = clear the source. `replace: false` = add.
- 🌍 **Country:** `country` works per offer or **once for the whole call** (next to `source`, e.g. `country: CH`). Order: country on the offer → country of the call → currency (`CHF` = Switzerland). An offer with a country only gets the **🏷️ at items whose store (or branch) is in that country** or that have no store yet, and **🛒 Buy here** only suggests stores from that country (exact name first: “Aldi Suisse” before “Aldi”). Set a store's country at the store or branch under **🌍 Country** (empty = country from Home Assistant). So Swiss offers no longer end up at a German store. ⚠️ A country that is only on your own hit sensor is not read by the list – it has to be in the call.
- Expired offers drop out by themselves. The action's response tells you how many arrived and which items they match.
- 🔒 The list **does not ask anywhere itself** – it only accepts what your automation sends. That's why reported offers are shown even with “Privacy on”.

```yaml
alias: Denner offers to the shopping list
description: Sends the hits of my Denner sensor as offers to the shopping list.
triggers:
  - trigger: state
    entity_id: sensor.denner_treffer
actions:
  - action: einkaufsliste.angebote_melden
    continue_on_error: true
    data:
      source: denner
      country: CH
      offers:
        - name: "{{ state_attr('sensor.denner_treffer', 'artikel') }}"
          store: Denner
          title: "{{ state_attr('sensor.denner_treffer', 'productName') }}"
          price: "{{ state_attr('sensor.denner_treffer', 'price_current') }}"
          regular_price: "{{ state_attr('sensor.denner_treffer', 'price_regular') }}"
          valid_until: "{{ state_attr('sensor.denner_treffer', 'validUntil') }}"
          url: "{{ state_attr('sensor.denner_treffer', 'productUrl') }}"
          currency: CHF
```

From **AppDaemon** it works directly, with as many hits as you like at once:

```python
self.call_service("einkaufsliste/angebote_melden", source="denner", country="CH", offers=[
    {"name": "Äpfel", "store": "Denner", "title": "Pink Lady 1 kg", "price": 2.95,
     "regular_price": 3.95, "valid_until": "2026-11-07", "currency": "CHF",
     "url": "https://www.example.com/aepfel"},
])
```

</details>

<details><summary><b>⏲️ Cooking timer on the dashboard and as an announcement</b></summary>

The cooking timer (in cooking view at each step) keeps running in Home Assistant even if the app is closed. For a simple phone alert you no longer need an automation: ⚙️ → Extras → **⏰ Timer alert**. You can see it like this:

- **By itself:** the shopping list card shows a chip with the remaining time on top for every running timer.
- **To pass on:** the sensor `sensor.einkaufsliste_kochtimer` shows the time of the next timer. If none is running but a finished one has not been dismissed yet, it shows that one's time (for up to 1 hour), so a dashboard line “DONE” can stay. It is only empty when there is no timer at all. How many are really running is in the attribute `laufend`. **Only the person who started a timer gets the beep, vibration and message in the card**; everyone sees the chips.
- **As a tile** (the next timer, HA writes “in 25 minutes”):

```yaml
type: tile
entity: sensor.einkaufsliste_kochtimer
name: Cooking timer
```

- **As a list of all timers** (Markdown card, with recipe name and remaining time):

```yaml
type: markdown
title: ⏲️ Cooking timer
content: >-
  {% for x in state_attr('sensor.einkaufsliste_kochtimer', 'timer') or [] %}
  - {{ '⏰ **' ~ x.name ~ '** – done!' if x.fertig else '⏲️ **' ~ x.name ~ '** – ' ~ (((as_datetime(x.ende) - now()).total_seconds() // 60) | int) ~ ' min left' }}
  {% else %}
  No timer running 😴
  {% endfor %}
```

- **Announcement or message when a timer is done:** the event `einkaufsliste_timer_fertig` comes with `label`, `recipe`, `step` and `by`. Example with a phone message (for Alexa or a speaker use your own service instead of `notify.notify`, e.g. from Alexa Media Player):

```yaml
alias: Cooking timer – message
description: Sends a message when a cooking timer of the shopping list is done.
triggers:
  - trigger: event
    event_type: einkaufsliste_timer_fertig
actions:
  - action: notify.notify
    continue_on_error: true
    data:
      title: "⏰ Cooking timer"
      message: "{{ trigger.event.data.recipe or 'Timer' }} · {{ trigger.event.data.label }} is done!"
```

The sensor also has the fields `naechster` (e.g. “Lasagna – Schritt 2”), `laufend` (running) and `fertig` (done). Up to 12 timers run at the same time.

</details>

</details>

---

## ❓ FAQ

**Where is the data stored?** Locally in Home Assistant (`/config/.storage/einkaufsliste.data`, photos in `/config/einkaufsliste_fotos`). No cloud. Your HA backups include it; ⚙️ → Data → Import & backup gives you an extra .zip.

**The card says “Integration not set up”.** Then step 3 of the installation is missing.

**Why are my categories German?** The integration was set up while Home Assistant was in German. Just rename them in ⚙️ → Categories – the guessing works by keywords in the category name (e.g. “Dairy”, “Frozen”, “Drinks”).

**Can I add store brands or category words for my country?** Yes, without programming: both live in their own files under `custom_components/einkaufsliste/data/` – `eigenmarken.json` (country as set in HA → chain → brands; unknown country = all combined) and `kategorien.json` (keywords in the category name + products per language, e.g. `de`, `en`, `nl`). Add yours and send a pull request 🙏

**When do new versions come out?** Official versions always on **Sundays**. On the other days there are only **test versions (beta)**. You see them in HACS (from Home Assistant 2026.11: Marketplace) by choosing ⋮ → “Redownload” on the shopping list and switching on **“Show beta versions”**. A beta can still have rough edges; the version is shown under ⚙️ → Credits.

**⏳ When will the next beta come?** To be honest: I build these integrations with the help of Claude (AI). How fast new betas come depends on how much Claude quota (tokens) is available. Once it is used up, I have to wait until it is refilled – no tokens, no betas. 😅 Thank you for your patience and understanding! 🙏

---

## 💙 Do you like the shopping list?

⭐ **Like the card? Give us a star:** on [GitHub](https://github.com/misterm2310/einkaufslisten-card), tap “⭐ Star” at the top right (free GitHub account needed) – that shows me how many people like the shopping list and helps others find it. The button is also under ⚙️ → Credits.

📊 **Download counter:** the “Downloads” badge at the top counts how often the ready-made ZIP file of the releases (betas and official versions together) was downloaded. Only GitHub counts this, nothing about you is sent. Under 🙏 Credits the same number appears as “about N downloads (as of last release)” – it is written into the ZIP at release time, the card asks nothing on the internet for it.

It is and stays **free**. If you like, you can send me a small donation via PayPal – completely voluntary: [paypal.me/MarcoStrickmann](https://paypal.me/MarcoStrickmann). The link is also under ⚙️ → Credits. Thank you! 🙏

[![PayPal](https://img.shields.io/badge/PayPal-Donate-0070BA?logo=paypal&logoColor=white)](https://paypal.me/MarcoStrickmann)

---

## 💡 Ideas, wishes and bugs

- **An idea or a wish?** Post it in the [Discussions](https://github.com/misterm2310/einkaufslisten-card/discussions) (category **Ideas**). Anyone can agree with 👍 and join in. **Polls** run there too.
- **Something not working?** Open an [issue](https://github.com/misterm2310/einkaufslisten-card/issues). Helpful: your version (under ⚙️ → Credits), what you did and what happened. The **🐞 Error log** (⚙️ → Health) often has the answer already; it can be copied with one tap.

---

## 🧪 For developers

<details><summary>Add store brands & dictionary, tests – <i>expand</i></summary>

**Adding store brands and the category dictionary – without programming:** both live in their own files under `custom_components/einkaufsliste/data/`:
- `eigenmarken.json` – by country (`DE`, `AT`, `CH` …, as set in HA under Settings → System → General) → chain → brands. Unknown country = all combined.
- `kategorien.json` – per category the keywords in the category name (`match`) and the products per language (`words`: `de`, `en`, `nl`, `fr` … are welcome).

Just add yours and send a pull request 🙏

```bash
pip install -r requirements_test.txt
pytest
```

There is also a **UI test** in a real browser (icons, page headers, cleanup line): `cd tests/ui && npm install && npx playwright install chromium && node ui.test.mjs`. It runs automatically on GitHub for every change.

---

</details>

License: MIT · Product data: [Open Food Facts](https://world.openfoodfacts.org) (ODbL) · Offline app icons: [Material Design Icons](https://pictogrammers.com) (Apache 2.0) · Offline app barcode reader: [ZXing-js](https://github.com/zxing-js/library) (Apache 2.0)
