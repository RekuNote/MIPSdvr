#define SDL_MAIN_HANDLED
#include "screens.hpp"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>

using namespace opente3;
namespace fs = std::filesystem;

std::vector<Recording> demo(){return {
 {1,"Coastlines","The Atlantic coast","A journey along wild coastlines, meeting the people and wildlife shaped by the sea.","TV Series","2026-11-22",60,true},
 {2,"Coastlines","Islands of the north","Explore the remote islands and their remarkable natural history.","TV Series","2026-11-15",60},
 {3,"The Night Sky","A new perspective","A guide to the stars, planets and discoveries changing our view of the universe.","TV Series","2026-11-21",45},
 {4,"An Autumn Journey","","A photographer returns home to rediscover a landscape and the memories it holds.","Movies","2026-11-20",110},
 {5,"Weekend Sport","Highlights","The best moments from the weekend's sporting events.","Sports","2026-11-19",90},
 {6,"World News","Evening edition","Reports and analysis from around the world.","News","2026-11-18",30},
 {7,"Little Explorers","Into the woods","A woodland adventure for curious young explorers.","Kids","2026-11-17",25},
 {8,"The Garden","Late autumn","Seasonal tasks and ideas for making the most of a garden all year round.","TV Series","2026-11-16",30,false,true}};}
std::vector<Recording> readLibrary(const fs::path&p){
 std::ifstream f(p);if(!f)throw std::runtime_error("Unable to open recording catalog: "+p.string());std::vector<Recording> rows;std::string line;int id=0;
 while(std::getline(f,line)){if(line.empty()||line[0]=='#')continue;std::stringstream in(line);std::array<std::string,6> c;for(auto&s:c)std::getline(in,s,'\t');if(c[0].empty())continue;int mins=30;try{mins=std::stoi(c[4]);}catch(...){}rows.push_back({++id,c[0],c[1],c[5],c[2],c[3],mins});}return rows;
}

bool keyboard(SDL_Keycode code, bool searching, Key& key) {
    switch (code) {
        case SDLK_UP: key = Key::Up; break;
        case SDLK_DOWN: key = Key::Down; break;
        case SDLK_LEFT: key = Key::Left; break;
        case SDLK_RIGHT: key = Key::Right; break;
        case SDLK_RETURN:
        case SDLK_KP_ENTER: key = Key::Select; break;
        case SDLK_SPACE: if (searching) return false; key = Key::Select; break;
        case SDLK_ESCAPE: key = Key::Back; break;
        case SDLK_BACKSPACE: if (searching) return false; key = Key::Back; break;
        case SDLK_HOME: key = Key::Home; break;
        case SDLK_t: if (searching) return false; key = Key::Home; break;
        case SDLK_g: if (searching) return false; key = Key::Guide; break;
        case SDLK_a: if (searching) return false; key = Key::Options; break;
        case SDLK_b: if (searching) return false; key = Key::Sort; break;
        case SDLK_c: if (searching) return false; key = Key::Categories; break;
        case SDLK_DELETE: key = Key::Clear; break;
        case SDLK_PAGEUP: key = Key::PageUp; break;
        case SDLK_PAGEDOWN: key = Key::PageDown; break;
        default: return false;
    }
    return true;
}

bool gamepad(Uint8 button, Key& key) {
    switch (button) {
        case SDL_CONTROLLER_BUTTON_DPAD_UP: key = Key::Up; break;
        case SDL_CONTROLLER_BUTTON_DPAD_DOWN: key = Key::Down; break;
        case SDL_CONTROLLER_BUTTON_DPAD_LEFT: key = Key::Left; break;
        case SDL_CONTROLLER_BUTTON_DPAD_RIGHT: key = Key::Right; break;
        case SDL_CONTROLLER_BUTTON_A: key = Key::Select; break;
        case SDL_CONTROLLER_BUTTON_B: key = Key::Back; break;
        case SDL_CONTROLLER_BUTTON_START: key = Key::Home; break;
        case SDL_CONTROLLER_BUTTON_GUIDE: key = Key::Guide; break;
        default: return false;
    }
    return true;
}

bool mouse(Renderer& view, Model& model, const SDL_MouseButtonEvent& input) {
    if (input.button == SDL_BUTTON_RIGHT) { model.key(Key::Back); return true; }
    if (input.button != SDL_BUTTON_LEFT) return false;
    float x, y;
    SDL_RenderWindowToLogical(view.native(), input.x, input.y, &x, &y);
    const auto inside = [x, y](SDL_Rect rect) {
        return x >= rect.x && x < rect.x + rect.w && y >= rect.y && y < rect.y + rect.h;
    };
    if (model.options) {
        if (!inside(ui::optionsList)) return false;
        model.option = (y - ui::optionsList.y) >= 60 ? 1 : 0;
        model.key(Key::Select);
        return true;
    }
    if (!model.notice.empty()) { model.key(Key::Select); return true; }
    if (inside({310, 0, 468, 70})) {
        const auto tab = static_cast<int>(x - 310) / 156;
        if (tab == 2) model.key(Key::Guide);
        else {
            model.key(Key::Home);
            if (tab == 1) { model.central = 0; model.key(Key::Select); }
        }
        return true;
    }

    if (model.screen == Screen::Central && inside(ui::homeMenu)) {
        model.central = static_cast<int>(y - ui::homeMenu.y) / ui::menuRow;
        model.key(Key::Select);
        return true;
    }
    if (model.screen == Screen::Shows) {
        if (model.showCategories && inside(ui::categories)) {
            model.category = static_cast<int>(y - ui::categories.y) / ui::categoryRow;
            model.row = 0;
            model.focus = 0;
            return true;
        }
        const auto rect = ui::showsList(model.showCategories);
        if (!inside(rect)) return false;
        const int count = static_cast<int>(model.groups().size());
        const int first = ui::firstVisible(model.row, count, ui::visibleShows);
        const int index = first + static_cast<int>(y - rect.y) / ui::showRow;
        if (index >= count || index >= first + ui::visibleShows) return false;
        model.row = index;
        model.focus = 1;
        if (input.clicks >= 2) model.key(Key::Select);
        return true;
    }
    if (model.screen == Screen::Group && inside(ui::groupList)) {
        const int count = static_cast<int>(model.episodes().size());
        const int first = ui::firstVisible(model.groupRow, count, ui::visibleShows);
        const int index = first + static_cast<int>(y - ui::groupList.y) / ui::showRow;
        if (index >= count || index >= first + ui::visibleShows) return false;
        model.groupRow = index;
        if (input.clicks >= 2) model.key(Key::Select);
        return true;
    }
    if (model.screen == Screen::Guide) {
        const SDL_Rect cells{ui::guideGrid.x, ui::guideGrid.y + ui::guideTimelineHeight,
                             ui::guideGrid.w, ui::guideRow * te3resources::guideRows};
        if (!inside(cells)) return false;
        const int count = static_cast<int>(model.channelOrder().size());
        const int first = ui::firstVisible(model.channel, count, te3resources::guideRows);
        const int index = first + static_cast<int>(y - cells.y) / ui::guideRow;
        if (index >= count) return false;
        model.channel = index;
        if (x < cells.x + ui::guideColumn) return true;
        const int width = (cells.w - ui::guideColumn) / guideSlotsVisible;
        model.timeslot = ui::guideFirstSlot(model.timeslot) +
                         static_cast<int>(x - cells.x - ui::guideColumn) / width;
        if (input.clicks >= 2) model.key(Key::Select);
        return true;
    }
    if (model.screen == Screen::Detail && inside({48, 473, 330, 54})) {
        model.key(Key::Select);
        return true;
    }
    return false;
}

struct Launch {
    fs::path assets;
    fs::path library;
    std::string screenshot;
    std::string screen;
    bool software = false;
    bool smoke = false;
    bool help = false;
};

Launch arguments(int argc, char** argv) {
    Launch launch;
    launch.assets = fs::path(OPENTE3_SOURCE_DIR) / "assets";
    if (char* base = SDL_GetBasePath()) {
        const auto executable = fs::u8path(base);
        SDL_free(base);
        if (fs::is_directory(executable / "assets/fonts")) launch.assets = executable / "assets";
        else if (fs::is_directory(executable / "../share/opente3/fonts")) {
            launch.assets = executable / "../share/opente3";
        }
    }

    for (int index = 1; index < argc; ++index) {
        const std::string flag = argv[index];
        const auto value = [&]() -> const char* {
            if (++index >= argc) throw std::runtime_error("Missing value for " + flag);
            return argv[index];
        };
        if (flag == "--assets") launch.assets = fs::u8path(value());
        else if (flag == "--library") launch.library = fs::u8path(value());
        else if (flag == "--screenshot") launch.screenshot = value();
        else if (flag == "--screen") launch.screen = value();
        else if (flag == "--software") launch.software = true;
        else if (flag == "--smoke-test") launch.smoke = true;
        else if (flag == "--help") launch.help = true;
        else throw std::runtime_error("Unknown argument " + flag);
    }
    return launch;
}

int main(int argc, char** argv) {
    try {
        const auto launch = arguments(argc, argv);
        if (launch.help) {
            std::cout << "OpenTE3 [--assets DIR] [--library catalog.tsv] [--software] "
                         "[--screen central|shows|guide] [--screenshot out.png] [--smoke-test]\n";
            return 0;
        }

        Renderer view(launch.assets, launch.software);
        Model model;
        model.recordings = launch.library.empty() ? demo() : readLibrary(launch.library);
        if (launch.screen == "shows") model.key(Key::Select);
        else if (launch.screen == "guide") model.key(Key::Guide);
        else if (!launch.screen.empty() && launch.screen != "central") {
            throw std::runtime_error("Unknown screen " + launch.screen);
        }

        std::unique_ptr<SDL_GameController, decltype(&SDL_GameControllerClose)> controller(
            nullptr, SDL_GameControllerClose);
        for (int index = 0; index < SDL_NumJoysticks() && !controller; ++index) {
            if (SDL_IsGameController(index)) controller.reset(SDL_GameControllerOpen(index));
        }

        if (launch.smoke) {
            model.key(Key::Home);
            model.central = 0;
            model.key(Key::Select);
            if (model.screen != Screen::Shows) throw std::runtime_error("My Shows navigation failed");
            model.key(Key::Guide);
            model.key(Key::PageDown);
            if (model.screen != Screen::Guide || model.timeslot != guideSlotsVisible) {
                throw std::runtime_error("Guide navigation failed");
            }
        }

        bool dirty = true;
        bool running = true;
        while (running) {
            if (dirty) {
                ui::render(view, model);
                if (!launch.screenshot.empty()) view.screenshot(launch.screenshot);
                SDL_RenderPresent(view.native());
                dirty = false;
                if (!launch.screenshot.empty() || launch.smoke) break;
            }

            SDL_Event event;
            if (!SDL_WaitEventTimeout(&event, 1000)) continue;
            do {
                if (event.type == SDL_QUIT) { running = false; break; }

                const bool searching = model.screen == Screen::Search;
                Key key = Key::Back;
                switch (event.type) {
                    case SDL_WINDOWEVENT:
                        if (event.window.event == SDL_WINDOWEVENT_EXPOSED ||
                            event.window.event == SDL_WINDOWEVENT_SIZE_CHANGED) dirty = true;
                        break;
                    case SDL_KEYDOWN: {
                        const auto code = event.key.keysym.sym;
                        if (code == SDLK_F11) {
                            const bool fullscreen = (SDL_GetWindowFlags(view.window()) & SDL_WINDOW_FULLSCREEN_DESKTOP) != 0;
                            SDL_SetWindowFullscreen(view.window(), fullscreen ? 0 : SDL_WINDOW_FULLSCREEN_DESKTOP);
                            dirty = true;
                        } else if (searching && code == SDLK_BACKSPACE && !model.search.empty()) {
                            do {
                                const auto byte = static_cast<unsigned char>(model.search.back());
                                model.search.pop_back();
                                if ((byte & 0xc0) != 0x80) break;
                            } while (!model.search.empty());
                            model.submenu = 0;
                            dirty = true;
                        } else if (keyboard(code, searching, key)) {
                            model.key(key);
                            dirty = true;
                        }
                        break;
                    }
                    case SDL_TEXTINPUT:
                        if (searching) {
                            model.search += event.text.text;
                            model.submenu = 0;
                            dirty = true;
                        }
                        break;
                    case SDL_CONTROLLERBUTTONDOWN:
                        if (gamepad(event.cbutton.button, key)) { model.key(key); dirty = true; }
                        break;
                    case SDL_MOUSEBUTTONDOWN:
                        if (mouse(view, model, event.button)) dirty = true;
                        break;
                }

                if (searching != (model.screen == Screen::Search)) {
                    if (searching) SDL_StopTextInput();
                    else SDL_StartTextInput();
                }
            } while (SDL_PollEvent(&event));
        }
        std::cout << "OpenTE3 closed successfully\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "OpenTE3: " << error.what() << '\n';
        return 1;
    }
}

