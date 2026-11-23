
- Saikei
  Goal: Build a tool that helps me manage work on my projects in cooperation with an AI agent
  - MVP
    Goal: Build a minimum viable product that can prove feasibility of the design
    - Framework
      Goal: Implement the framework on which the MVP can be built
      - Entrypoints - Done
        Goal: create the raw entrypoints for the agent (CLI) and the human (web UI)
      - Data framework - Done
        Goal: Define the data framework and basic models of the system. Including Picking an ORM, database, migration system, decide where the data is saved (in-project vs system wide)
    - Project setup - Done
      Goal: Provide a way to start a new project
    - Naming - Done
      Goal: Improve project name (bonsaika) to be more interesting and the elements like `goal` to be more meaningful and unambiguous (root goal could mean the root goal in the tree or the root goal property of a goal node)
    - Goal Lifecycle
      Goal: Provide a way to create (branch), render, edit, prioritise a goal from the CLI and UI
      - Create (Branch) Goal CLI - Done
        Goal: A new sub-goal can be created from the CLI
      - Render Goals
        Goal: The CLI and UI have ways to render the tree and the goals
        - CLI render list - Done
          Goal: the CLI can render a list of goals with ID in order of priorities. By default only todo and doing.
        - CLI render goal - Done
          Goal: the CLI can render a specific goal (passed by ID) in markdown, showing the title and the goal.
        - UI render tree - Done
          Goal: the UI can render the tree of goals like defined in the mockup. It also shows the goal id in the title
        - UI details view - Done
          Goal: When clicking a goal in the UI it opens a details view for that goal to the side, showing the goal
      - Edit Goal - Done
        Goal: The title and the goal can be updated in the UI and CLI
      - Create (Branch) Goal UI - Done
        Goal: A new sub-goal can be created from the UI
      - Goal Prioritisation
        Goal: A goal can be re-prioritised through dragging in the ui and in the CLI
      - Status Changes
        Goal: CLI and UI are able to set the status of a goal
      - Pruning (deleting)
        Goal: Be able to prune branches and leaves from the tree
    - AI skill
      Goal: Write a skill that helps agents understand how to use this tool
    - Use for this project
      Goal: This project can use itself for project management
    - Release
      Goal: The project can be easily installed and used in other projects
  - Undo/redo (cmd-z)
    Goal: add undo functionality for all actions in the UI in a way that can be reused by upcoming features to hook into easily

