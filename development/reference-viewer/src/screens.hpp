#pragma once

#include "navigation.hpp"
#include "renderer.hpp"
#include "resources.hpp"

namespace opente3::ui {

constexpr SDL_Color background{17, 24, 34, 255};
constexpr SDL_Color card{27, 38, 49, 255};
constexpr SDL_Color alternate{32, 46, 59, 255};
constexpr SDL_Color pressed{255, 207, 128, 255};
constexpr SDL_Color foreground{243, 244, 245, 255};
constexpr SDL_Color secondary{171, 185, 199, 255};
constexpr SDL_Color dark{18, 27, 35, 255};

constexpr SDL_Rect homeMenu{48, 206, 516, 280};
constexpr SDL_Rect categories{48, 202, 250, 420};
constexpr SDL_Rect groupList{48, 202, 790, 420};
constexpr SDL_Rect optionsList{356, 310, 568, 120};
constexpr SDL_Rect guideGrid{48, 266, 1184, 320};
constexpr int guideColumn = 192;
constexpr int guideTimelineHeight = 40;
constexpr int guideRow = 40;
constexpr int showRow = 46;
constexpr int visibleShows = 9;
constexpr int categoryRow = 42;
constexpr int menuRow = 56;

inline int fontSize(const char* key, int fallback) {
    const auto value = te3resources::text.find(key);
    return value == te3resources::text.end() ? fallback : std::stoi(value->second);
}

inline std::string resource(const std::map<std::string, std::string>& table, const char* key) {
    const auto match = table.find(key);
    return match == table.end() ? std::string{} : match->second;
}

inline SDL_Rect row(SDL_Rect area, int index, int height) {
    return {area.x, area.y + index * height, area.w, height};
}

inline SDL_Rect showsList(bool categoryVisible) {
    return categoryVisible ? SDL_Rect{324, 202, 515, 420} : groupList;
}

inline int firstVisible(int selected, int total, int visible) {
    return std::clamp(selected - visible + 1, 0, std::max(0, total - visible));
}

inline int guideFirstSlot(int selected) {
    return std::min(selected / guideSlotsVisible * guideSlotsVisible, guideSlotsPerDay - guideSlotsVisible);
}

inline void listRow(Renderer& view, SDL_Rect rect, const std::string& text, int size, bool focused) {
    view.box({rect.x, rect.y, rect.w, rect.h - 2}, focused ? pressed : card);
    view.line(text, {rect.x + 18, rect.y, rect.w - 36, rect.h - 2}, size, focused ? dark : foreground);
}

inline void header(Renderer& view, Screen screen) {
    view.box({0, 0, 1280, 70}, card);
    view.box({48, 26, 4, 18}, pressed);
    view.line("OpenTE3", {64, 0, 200, 70}, 28, foreground);
    constexpr std::array<const char*, 3> names{"Home", "My Shows", "Guide"};
    const int active = screen == Screen::Guide ? 2 :
                       (screen == Screen::Shows || screen == Screen::Group || screen == Screen::Detail) ? 1 : 0;
    for (int index = 0; index < static_cast<int>(names.size()); ++index) {
        const int x = 310 + index * 156;
        view.line(names[index], {x, 0, 138, 68}, 25, index == active ? pressed : secondary);
        if (index == active) view.box({x, 66, 100, 4}, pressed);
    }
}

inline void pageTitle(Renderer& view, const std::string& title) {
    view.line(title, {48, 92, 1184, 76}, fontSize("EncoreFontTitle_Size", 44),
              foreground, FontFace::EncoreThin);
}

inline void footer(Renderer& view, const std::string& keys) {
    view.box({48, 655, 1184, 1}, alternate);
    view.line(keys, {48, 660, 1184, 48}, fontSize("EncoreFontTip_Size", 22), secondary);
}

inline void central(Renderer& view, const Model& model) {
    pageTitle(view, "Central");
    const std::array names{
        resource(te3resources::central, "MY_SHOWS_TITLE"), std::string("Guide"),
        resource(te3resources::central, "APPS_MENU_TITLE"),
        resource(te3resources::central, "SEARCH_ONEPASS_MENU_TITLE"),
        resource(te3resources::central, "SETTINGS_MENU_TITLE"),
    };
    constexpr std::array<const char*, 5> descriptions{
        "Browse your recording library by series or category.",
        "See what's on and add programs to the local To Do List.",
        "View connected apps.",
        "Search recordings, manage your OnePass list, or open the To Do List.",
        "Open settings and messages.",
    };
    for (int index = 0; index < static_cast<int>(names.size()); ++index) {
        listRow(view, row(homeMenu, index, menuRow), names[index],
                fontSize("EncoreFontMenuItems_Size", 28), model.central == index);
    }
    view.box({610, 206, 622, 280}, card);
    view.line(names[model.central], {644, 228, 553, 60}, 34, foreground, FontFace::EncoreThin);
    view.paragraph(descriptions[model.central], {644, 311, 545, 132}, 27, secondary);
    footer(view, "Enter  Open     G  Guide");
}

inline void recordingSummary(Renderer& view, const Recording& recording, int count) {
    view.box({865, 202, 367, 420}, card);
    view.paragraph(recording.title, {888, 224, 319, 86}, 34, foreground, FontFace::EncoreThin);
    view.line(count > 1 ? std::to_string(count) + " episodes" : recording.category,
              {888, 312, 319, 36}, 23, pressed);
    view.line(recording.episode, {888, 355, 319, 37}, 25, foreground);
    view.paragraph(recording.description, {888, 399, 319, 150}, 23, secondary);
    view.line(recording.date, {888, 567, 319, 34}, 22, secondary);
}

inline void shows(Renderer& view, const Model& model) {
    pageTitle(view, resource(te3resources::shows, "MYSHOWS_TITLE"));
    view.line(model.byName ? "Sorted by name" : "Sorted by date", {980, 105, 250, 56}, 22, secondary);
    const auto list = showsList(model.showCategories);
    if (model.showCategories) {
        for (int index = 0; index < static_cast<int>(model.categories.size()); ++index) {
            const auto rect = row(categories, index, categoryRow);
            const bool active = index == model.category && model.focus == 0;
            if (index == model.category && !active) view.box({rect.x, rect.y, 4, rect.h - 2}, pressed);
            const SDL_Rect inset{rect.x + 6, rect.y, rect.w - 6, rect.h};
            listRow(view, inset, model.categories[index], 23, active);
        }
    }

    const auto groups = model.groups();
    if (groups.empty()) {
        view.box(list, card);
        view.line("No shows in this category", {list.x + 20, list.y + 26, list.w - 40, 50}, 26, secondary);
    }
    const auto visible = model.visible();
    const int first = firstVisible(model.row, static_cast<int>(groups.size()), visibleShows);
    for (int index = first; index < static_cast<int>(groups.size()) && index < first + visibleShows; ++index) {
        const Recording* latest = nullptr;
        int count = 0;
        for (int id : visible) {
            const auto& recording = model.recordings[id];
            if (recording.title != groups[index]) continue;
            if (!latest || latest->date < recording.date) latest = &recording;
            ++count;
        }

        const bool focused = index == model.row && model.focus == 1;
        const auto rect = row(list, index - first, showRow);
        view.box({rect.x, rect.y, rect.w, rect.h - 2}, focused ? pressed : card);
        const auto ink = focused ? dark : foreground;
        const auto label = groups[index] + (count > 1 ? "  (" + std::to_string(count) + ")" : "");
        view.line(label, {rect.x + 16, rect.y, rect.w - 146, rect.h},
                  fontSize("EncoreFontListItems_Size", 28), ink);
        if (latest) {
            view.line(latest->date, {rect.x + rect.w - 113, rect.y, 102, rect.h},
                      20, focused ? dark : secondary);
            if (index == model.row) recordingSummary(view, *latest, count);
        }
    }
    footer(view, "Enter  Open     A  Options     B  Sort     C  Categories     G  Guide");
}

inline void recordings(Renderer& view, const Model& model) {
    pageTitle(view, model.folder);
    const auto episodes = model.episodes();
    const int first = firstVisible(model.groupRow, static_cast<int>(episodes.size()), visibleShows);
    for (int index = first; index < static_cast<int>(episodes.size()) && index < first + visibleShows; ++index) {
        const auto& item = model.recordings[episodes[index]];
        listRow(view, row(groupList, index - first, showRow), item.episode.empty() ? item.title : item.episode,
                28, model.groupRow == index);
    }
    if (!episodes.empty()) recordingSummary(view, model.recordings[episodes[model.groupRow]], 1);
    else view.line("This folder is empty", {48, 202, 990, 54}, 26, secondary);
    footer(view, "Enter  Details     Delete  " + std::string(model.category == 9 ? "Restore" : "Remove") +
                 "     Esc  Back");
}

inline void guide(Renderer& view, const Model& model) {
    using Font = FontFace;
    pageTitle(view, "Guide");
    const auto order = model.channelOrder();
    const int service = order[model.channel];
    const auto selected = guideProgram(service, model.timeslot);
    view.box({48, 178, 1184, 72}, card);
    view.line(std::string(selected.title), {66, 178, 670, 72}, 30, foreground, Font::GuideLight);
    view.line(std::string(guideChannels[service].name) + "  •  " + guideTime(selected.start),
              {763, 178, 450, 72}, 26, pressed, Font::GuideLight);

    constexpr int slotWidth = (guideGrid.w - guideColumn) / guideSlotsVisible;
    const int firstSlot = guideFirstSlot(model.timeslot);
    view.box({guideGrid.x, guideGrid.y, guideGrid.w, guideTimelineHeight}, alternate);
    view.line(std::string(guideFilters[model.guideFilter]),
              {guideGrid.x + 12, guideGrid.y, guideColumn - 24, guideTimelineHeight},
              23, secondary, Font::GuideLight);
    for (int slot = 0; slot < guideSlotsVisible; ++slot) {
        const int x = guideGrid.x + guideColumn + slot * slotWidth;
        view.line(guideTime(firstSlot + slot), {x + 12, guideGrid.y, slotWidth - 24, guideTimelineHeight},
                  25, secondary, Font::GuideThin);
    }

    const int firstRow = firstVisible(model.channel, static_cast<int>(order.size()), te3resources::guideRows);
    for (int index = firstRow; index < static_cast<int>(order.size()) &&
         index < firstRow + te3resources::guideRows; ++index) {
        const auto channel = order[index];
        const auto& station = guideChannels[channel];
        const int y = guideGrid.y + guideTimelineHeight + (index - firstRow) * guideRow;
        const SDL_Color fill = index % 2 == 0 ? card : alternate;
        view.box({guideGrid.x, y, guideColumn - 2, guideRow - 2}, fill);
        view.line(std::to_string(station.number) + "  " + std::string(station.name),
                  {guideGrid.x + 12, y, guideColumn - 24, guideRow}, 24,
                  index == model.channel ? pressed : foreground, Font::GuideLight);

        const int last = firstSlot + guideSlotsVisible;
        for (int slot = firstSlot; slot < last;) {
            const auto item = guideProgram(channel, slot);
            const int end = std::min(last, item.start + item.slots);
            const int x = guideGrid.x + guideColumn + (slot - firstSlot) * slotWidth;
            const int width = (end - slot) * slotWidth;
            const bool active = index == model.channel && slot <= model.timeslot && model.timeslot < end;
            view.box({x, y, width - 2, guideRow - 2}, active ? pressed : fill);
            view.line(std::string(item.title), {x + 12, y, width - 24, guideRow},
                      26, active ? dark : foreground, Font::GuideLight);
            slot = end;
        }
    }
    footer(view, "Sample listings     A  Options     B  Sort     C  Filter     PgUp / PgDn  Time     Enter  To Do List");
}

inline std::vector<std::string> menuItems(const Model& model) {
    switch (model.screen) {
        case Screen::Manage: return {"Search", "Manage OnePass", "To Do List", "Recordings", "Suggestions", "Recently Deleted"};
        case Screen::Search: {
            std::vector<std::string> results;
            for (int id : model.searchResults()) results.push_back(model.recordings[id].title);
            return results;
        }
        case Screen::OnePass: {
            auto groups = model.groups();
            for (auto& group : groups) {
                if (std::find(model.onePasses.begin(), model.onePasses.end(), group) != model.onePasses.end()) {
                    group += "  •  On";
                }
            }
            return groups;
        }
        case Screen::ToDo: return model.scheduled;
        default: return {};
    }
}

inline const char* menuTitle(Screen screen) {
    switch (screen) {
        case Screen::Manage: return "Search, OnePass, & Manage";
        case Screen::Search: return "Search";
        case Screen::OnePass: return "Manage OnePass";
        case Screen::ToDo: return "To Do List";
        case Screen::Apps: return "Apps";
        default: return "Settings & Messages";
    }
}

inline void menu(Renderer& view, const Model& model) {
    pageTitle(view, menuTitle(model.screen));
    const auto items = menuItems(model);
    const auto list = model.screen == Screen::Search ? SDL_Rect{48, 262, 790, 368} : groupList;
    if (model.screen == Screen::Search) {
        const SDL_Rect field{48, 202, 790, 46};
        view.box(field, alternate);
        view.line(model.search.empty() ? "Type a recording title" : model.search,
                  {64, 202, 752, 46}, 26, model.search.empty() ? secondary : foreground);
    }
    const int count = static_cast<int>(items.size());
    const int first = firstVisible(model.submenu, count, 8);
    for (int index = first; index < count && index < first + 8; ++index) {
        listRow(view, row(list, index - first, showRow), items[index], 27, model.submenu == index);
    }
    if (items.empty()) {
        const char* message = model.screen == Screen::ToDo ? "Nothing scheduled" :
                              model.screen == Screen::Search ? "No matching recordings" :
                              model.screen == Screen::OnePass ? "No recording series available" :
                              "No device service is connected";
        view.line(message, {list.x, list.y, list.w, 60}, 26, secondary);
    }
    footer(view, model.screen == Screen::Search ? "Enter  Open recording     Esc  Back" : "Esc  Back");
}

inline void render(Renderer& view, const Model& model) {
    view.clear(background);
    header(view, model.screen);
    switch (model.screen) {
        case Screen::Central: central(view, model); break;
        case Screen::Shows: shows(view, model); break;
        case Screen::Group: recordings(view, model); break;
        case Screen::Guide: guide(view, model); break;
        case Screen::Detail: {
            const auto& item = model.recordings[model.selected];
            pageTitle(view, item.episode.empty() ? item.title : item.episode);
            recordingSummary(view, item, 1);
            view.paragraph(item.description, {48, 202, 745, 210}, 29, foreground);
            listRow(view, {48, 473, 330, 54}, "Play", 28, true);
            footer(view, "Enter  Play     Delete  " + std::string(item.deleted ? "Restore" : "Remove") +
                         "     Esc  Back");
            break;
        }
        default: menu(view, model); break;
    }
    if (model.options || !model.notice.empty()) {
        const bool listing = model.screen == Screen::Guide;
        view.box({0, 0, 1280, 720}, {0, 0, 0, 165});
        view.box({328, 202, 624, 318}, card);
        view.line(model.options ? (listing ? "Guide options" : "My Shows options") : "OpenTE3",
                  {356, 224, 568, 57}, 36, foreground, FontFace::EncoreThin);
        if (model.options) {
            const std::string first = listing ? "Channels  •  " + std::string(guideFilters[model.guideFilter])
                                              : model.byName ? "Sort  •  By name" : "Sort  •  By date";
            const std::string second = listing ? (model.guideByName ? "Sort  •  By name" : "Sort  •  By number")
                                               : (model.showCategories ? "Categories  •  Shown" : "Categories  •  Hidden");
            listRow(view, row(optionsList, 0, 60), first, 28, model.option == 0);
            listRow(view, row(optionsList, 1, 60), second, 28, model.option == 1);
            view.line("Enter  Change     Esc  Close", {356, 442, 568, 52}, 23, secondary);
        } else {
            view.paragraph(model.notice, {356, 310, 568, 116}, 28, foreground);
            view.line(model.recordPending ? "Enter  Add     Esc  Cancel" : "Enter / Esc  Close",
                      {356, 442, 568, 52}, 23, secondary);
        }
    }
}

}

